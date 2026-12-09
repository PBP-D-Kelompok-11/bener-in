from django.contrib.auth import authenticate, login, logout
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from authentication.models import Customer, MitraReparasi
from locations.services import nearby_mitra
from mitra.models import Mitra
from repair.models import RepairRequest
from reviews.impact import get_impact_summary
from reviews.models import Review

from .repair_views import repair_list as repair_list
from .serializers import (
    AccountSerializer,
    ImpactSummarySerializer,
    LoginSerializer,
    MitraSerializer,
    MitraUpdateSerializer,
    NearbyMitraQuerySerializer,
    RepairSerializer,
    ReviewSerializer,
)


def _sync_legacy_mitra(mitra_user):
    """Sinkronkan perubahan profil MitraReparasi ke model Mitra legacy di website."""
    owner = Customer.objects.filter(username=mitra_user.username).first()
    if owner is None:
        return

    layanan_str = (
        ', '.join(mitra_user.layanan)
        if isinstance(mitra_user.layanan, list)
        else str(mitra_user.layanan or '')
    )

    Mitra.objects.update_or_create(
        user=owner,
        defaults={
            'nama_toko': mitra_user.nama_usaha,
            'layanan': layanan_str,
            'alamat': mitra_user.alamat,
            'kontak': mitra_user.no_hp,
        },
    )


@api_view(['GET'])
@permission_classes([AllowAny])
def csrf_token(request):
    return Response(
        {'csrf_token': get_token(request)},
        headers={'Cache-Control': 'no-store'},
    )


@method_decorator(csrf_protect, name='dispatch')
class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        credentials = LoginSerializer(data=request.data)
        credentials.is_valid(raise_exception=True)
        user = authenticate(request, **credentials.validated_data)
        if user is None:
            return Response(
                {'detail': 'Username atau kata sandi salah.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        login(request, user)
        return Response(
            {'user': AccountSerializer(user).data, 'csrf_token': get_token(request)},
            headers={'Cache-Control': 'no-store'},
        )


@api_view(['GET'])
def me(request):
    return Response(
        AccountSerializer(request.user).data,
        headers={'Cache-Control': 'no-store'},
    )


@api_view(['POST'])
def sign_out(request):
    logout(request)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['GET', 'PATCH'])
def mitra_me(request):
    if not isinstance(request.user, MitraReparasi):
        raise PermissionDenied()

    if request.method == 'GET':
        return Response(
            MitraSerializer(request.user, context={'request': request}).data,
            headers={'Cache-Control': 'no-store'},
        )

    serializer = MitraUpdateSerializer(
        request.user,
        data=request.data,
        partial=True,
    )
    serializer.is_valid(raise_exception=True)
    with transaction.atomic():
        serializer.save()
        _sync_legacy_mitra(request.user)

    return Response(
        MitraSerializer(request.user, context={'request': request}).data,
        headers={'Cache-Control': 'no-store'},
    )


@api_view(['GET'])
@permission_classes([AllowAny])
def mitra_detail(request, pk):
    mitra = get_object_or_404(MitraReparasi, pk=pk, is_active=True)
    return Response(MitraSerializer(mitra, context={'request': request}).data)


@api_view(['GET'])
@permission_classes([AllowAny])
def mitra_nearby(request):
    query = NearbyMitraQuerySerializer(data=request.query_params)
    query.is_valid(raise_exception=True)
    try:
        nearby = nearby_mitra(**query.validated_data)
    except ValueError as exc:
        raise ValidationError({'detail': str(exc)}) from exc

    results = [
        {
            **MitraSerializer(mitra, context={'request': request}).data,
            'distance_km': round(distance, 2),
        }
        for distance, mitra in nearby
    ]
    return Response({'results': results})


@api_view(['GET'])
def impact_summary(request):
    if not isinstance(request.user, Customer):
        raise PermissionDenied()

    completed = RepairRequest.objects.filter(
        customer=request.user,
        status=RepairRequest.Status.COMPLETED,
    ).count()
    return Response(
        ImpactSummarySerializer(get_impact_summary(completed)).data,
        headers={'Cache-Control': 'no-store'},
    )


@api_view(['GET', 'POST'])
def review_list(request):
    if not isinstance(request.user, Customer):
        raise PermissionDenied()

    if request.method == 'GET':
        reviews = Review.objects.filter(
            repair_request__customer=request.user
        ).select_related(
            'repair_request__mitra',
            'repair_request__customer'
        )

        serializer = ReviewSerializer(reviews, many=True)

        return Response({'results': serializer.data})

    elif request.method == 'POST':
        serializer = ReviewSerializer(
            data=request.data,
            context={'request': request}
        )

        serializer.is_valid(raise_exception=True)

        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError:
            raise ValidationError({
                'repair_request': 'Reparasi ini sudah memiliki review.'
            })

        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED
        )


@api_view(['GET', 'PATCH', 'DELETE'])
def review_detail(request, pk):
    if not isinstance(request.user, Customer):
        raise PermissionDenied()

    review = get_object_or_404(
        Review,
        pk=pk,
        repair_request__customer=request.user
    )

    if request.method == 'GET':
        serializer = ReviewSerializer(review)

        return Response(serializer.data)

    elif request.method == 'PATCH':
        serializer = ReviewSerializer(
            review,
            data=request.data,
            partial=True,
            context={'request': request}
        )

        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(serializer.data)

    elif request.method == 'DELETE':
        review.delete()

        return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['GET'])
def pending_reviews(request):
    if not isinstance(request.user, Customer):
        raise PermissionDenied()

    repairs = RepairRequest.objects.filter(
        customer=request.user,
        status=RepairRequest.Status.COMPLETED,
        review__isnull=True
    )

    serializer = RepairSerializer(repairs, many=True)

    return Response({'results': serializer.data})


@api_view(['GET'])
@permission_classes([AllowAny])
def mitra_reviews(request, pk):
    mitra = get_object_or_404(
        MitraReparasi,
        pk=pk,
        is_active=True
    )

    reviews = Review.objects.filter(
        repair_request__mitra=mitra
    ).select_related(
        'repair_request__mitra',
        'repair_request__customer'
    )

    stats = reviews.aggregate(
        average=Avg('rating'),
        total=Count('pk')
    )

    results = []

    for review in reviews:
        results.append({
            'id': review.pk,
            'customer_name': review.customer.get_short_name(),
            'item_name': review.repair_request.item_name,
            'rating': review.rating,
            'comment': review.comment,
            'created_at': review.created_at
        })

    average = stats['average']

    if average is not None:
        average = round(average, 1)

    return Response({
        'mitra_id': mitra.pk,
        'mitra_name': mitra.nama_usaha,
        'average_rating': average,
        'total_reviews': stats['total'],
        'results': results
    })