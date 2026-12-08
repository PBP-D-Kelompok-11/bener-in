from uuid import UUID

from django.core.exceptions import ValidationError as ModelValidationError
from django.db import IntegrityError, transaction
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
    RepairTransitionSerializer,
    allowed_transitions,
)
from .serializers import RepairSerializer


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


@api_view(['GET', 'POST'])
def repair_list(request):
    if request.method == 'POST':
        return _create_repair(request)

    repairs = _scoped_repairs(request.user).select_related('mitra')
    latest = repairs.order_by('-created_at', '-pk')[:50]
    return Response(
        {'results': RepairSerializer(latest, many=True).data},
        headers={'Cache-Control': 'no-store'},
    )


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
