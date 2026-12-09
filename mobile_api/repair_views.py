from uuid import UUID

from django.core.exceptions import ValidationError as ModelValidationError
from django.db import IntegrityError, transaction
from django.db.models import Case, Count, Q, Value, When
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.response import Response

from authentication.models import Customer, MitraReparasi
from repair.models import RepairRequest

from .repair_serializers import (
    RepairCreateSerializer,
    RepairDetailSerializer,
    RepairEditSerializer,
    RepairInputSerializer,
    RepairListQuerySerializer,
    RepairTransitionSerializer,
    allowed_transitions,
)
from .serializers import RepairSerializer


REPAIR_PAGE_SIZE = 50
PENDING = RepairRequest.Status.PENDING
MITRA_ACTIVE_STATUSES = (RepairRequest.Status.ACCEPTED, RepairRequest.Status.IN_PROGRESS)
OPEN_STATUSES = (PENDING, *MITRA_ACTIVE_STATUSES)


class RepairConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = 'The repair could not be saved. Reload and try again.'
    default_code = 'repair_conflict'


def _scoped_repairs(user, *, actor_type=None):
    if user.is_active:
        if isinstance(user, Customer) and actor_type in (None, Customer):
            return RepairRequest.objects.filter(customer=user)
        if isinstance(user, MitraReparasi) and actor_type in (None, MitraReparasi):
            return RepairRequest.objects.filter(mitra=user)
    raise PermissionDenied()


def _detail_response(request, repair, *, status_code=status.HTTP_200_OK):
    return Response(
        RepairDetailSerializer(repair, context={'request': request}).data,
        status=status_code,
        headers={'Cache-Control': 'no-store'},
    )


def _status_conflict(repair):
    return RepairConflict({
        'detail': 'The request status changed. Reload and try again.',
        'current_status': repair.status,
    })


def _model_errors(exc):
    if hasattr(exc, 'message_dict'):
        return ValidationError({
            'mitra_id' if field == 'mitra' else field: messages
            for field, messages in exc.message_dict.items()
        })
    return ValidationError({'non_field_errors': exc.messages})


def _submission_token(request):
    try:
        key = UUID(request.headers.get('Idempotency-Key', ''))
    except ValueError:
        key = None
    if key is None or key.version != 4:
        raise ValidationError({
            'idempotency_key': ['Use a UUID v4 in the Idempotency-Key header.'],
        })
    return f'mobile:{request.user.pk}:{key.hex}'


@transaction.atomic
def _create_repair(request):
    owned = _scoped_repairs(request.user, actor_type=Customer)
    token = _submission_token(request)
    existing = owned.select_for_update().filter(submission_token=token)
    repair = existing.first()
    if repair is not None:
        return _detail_response(request, repair)

    serializer = RepairCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    try:
        repair = RepairRequest.objects.create(
            customer=request.user,
            submission_token=token,
            **serializer.validated_data,
        )
    except (IntegrityError, ModelValidationError) as exc:
        # The model's atomic save rolls back before checking for a competing insert.
        repair = existing.first()
        if repair is not None:
            return _detail_response(request, repair)
        if isinstance(exc, ModelValidationError):
            raise _model_errors(exc) from exc
        raise RepairConflict() from exc
    return _detail_response(request, repair, status_code=status.HTTP_201_CREATED)


def _repair_overview(repairs, *, is_mitra):
    priorities = [When(status__in=OPEN_STATUSES, then=Value(1))]
    if is_mitra:
        priorities.insert(0, When(status=PENDING, then=Value(0)))
    preview = repairs.order_by(Case(*priorities, default=Value(2)), '-created_at', '-pk')[:2]
    overview = {'preview': RepairSerializer(preview, many=True).data}
    if is_mitra:
        overview['counts'] = repairs.aggregate(
            pending=Count('pk', filter=Q(status=PENDING)),
            active=Count('pk', filter=Q(status__in=MITRA_ACTIVE_STATUSES)),
            history=Count('pk', filter=~Q(status__in=OPEN_STATUSES)),
        )
    return overview


@api_view(['GET', 'POST'])
def repair_list(request):
    if request.method == 'POST':
        return _create_repair(request)

    repairs = _scoped_repairs(request.user).select_related('mitra').order_by('-created_at', '-pk')
    headers = {'Cache-Control': 'no-store'}
    if not {'scope', 'before'}.intersection(request.query_params):
        return Response(
            {'results': RepairSerializer(repairs[:REPAIR_PAGE_SIZE], many=True).data},
            headers=headers,
        )

    query = RepairListQuerySerializer(data=request.query_params.dict())
    query.is_valid(raise_exception=True)
    scope = query.validated_data['scope']
    before = query.validated_data.get('before')
    is_mitra = isinstance(request.user, MitraReparasi)
    page = repairs
    if scope == 'pending':
        page = page.filter(status=PENDING)
    elif scope == 'active':
        page = page.filter(status__in=MITRA_ACTIVE_STATUSES if is_mitra else OPEN_STATUSES)
    elif scope == 'history':
        page = page.exclude(status__in=OPEN_STATUSES)
    if before is not None:
        anchor = repairs.filter(pk=before).values('created_at').first()
        if anchor is None:
            raise ValidationError({'before': 'Invalid repair cursor. Reload the list.'})
        created_at = anchor['created_at']
        page = page.filter(Q(created_at__lt=created_at) | Q(created_at=created_at, pk__lt=before))

    rows = list(page[:REPAIR_PAGE_SIZE + 1])
    data = {
        'results': RepairSerializer(rows[:REPAIR_PAGE_SIZE], many=True).data,
        'next_before': rows[REPAIR_PAGE_SIZE - 1].pk if len(rows) > REPAIR_PAGE_SIZE else None,
    }
    if scope == 'all' and before is None:
        data.update(_repair_overview(repairs, is_mitra=is_mitra))
    return Response(data, headers=headers)


@api_view(['GET', 'PATCH'])
@transaction.atomic
def repair_detail(request, pk):
    actor_type = Customer if request.method == 'PATCH' else None
    repairs = _scoped_repairs(request.user, actor_type=actor_type)
    # Read status and history under the same row lock used by status transitions.
    repair = get_object_or_404(repairs.select_for_update(), pk=pk)
    if request.method == 'GET':
        return _detail_response(request, repair)

    if repair.status != RepairRequest.Status.PENDING:
        raise _status_conflict(repair)

    serializer = RepairEditSerializer(data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    fields = serializer.validated_data
    if fields:
        for name, value in fields.items():
            setattr(repair, name, value)
        try:
            repair.save(update_fields=[*fields, 'updated_at'])
        except ModelValidationError as exc:
            raise _model_errors(exc) from exc
        except IntegrityError as exc:
            raise RepairConflict() from exc
    return _detail_response(request, repair)


def _transition(request, repair, target, *, reason=''):
    try:
        repair.transition_to(target, request.user, reason=reason)
    except ModelValidationError as exc:
        raise _model_errors(exc) from exc
    except IntegrityError as exc:
        raise RepairConflict() from exc
    return _detail_response(request, repair)


@api_view(['POST'])
@transaction.atomic
def repair_cancel(request, pk):
    repairs = _scoped_repairs(request.user, actor_type=Customer).select_for_update()
    repair = get_object_or_404(repairs, pk=pk)
    if repair.status != RepairRequest.Status.PENDING:
        raise _status_conflict(repair)
    RepairInputSerializer(data=request.data).is_valid(raise_exception=True)
    return _transition(request, repair, RepairRequest.Status.CANCELLED)


@api_view(['POST'])
@transaction.atomic
def repair_transition(request, pk):
    repairs = _scoped_repairs(request.user, actor_type=MitraReparasi).select_for_update()
    repair = get_object_or_404(repairs, pk=pk)
    serializer = RepairTransitionSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    fields = serializer.validated_data
    if repair.status != fields['expected_status']:
        raise _status_conflict(repair)
    target = fields['target_status']
    if target not in allowed_transitions(repair, request.user.role):
        raise ValidationError({
            'target_status': ['This status transition is not allowed.'],
        })
    return _transition(request, repair, target, reason=fields['reason'])
