from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework import status

from authentication.models import Customer, MitraReparasi
from locations.models import SavedPlace
from locations.serializers import SavedPlaceSerializer
from locations.services import place_for_mitra

from django.shortcuts import get_object_or_404

@api_view(['GET', 'POST'])
def saved_list(request):
    if not isinstance(request.user, Customer):
        raise PermissionDenied()
    
    if request.method == 'GET':

        items = SavedPlace.objects.filter(customer=request.user)
        return Response({'results': SavedPlaceSerializer(items, many=True).data})

    elif request.method == 'POST':
        serializer = SavedPlaceSerializer(data = request.data)
        serializer.is_valid(raise_exception=True)

        try:
            mitra_id = int(request.data.get('mitra_id'))
        except(TypeError, ValueError):
            raise ValidationError({'mitra_id' : ['Mitra wajib dipilih.']})
        mitra = get_object_or_404(MitraReparasi, pk=mitra_id, is_active=True)
        place = place_for_mitra(mitra)

        existing = SavedPlace.all_objects.filter(
            customer=request.user, place=place,
        ).first()
        if existing and not existing.is_deleted:
            return Response(SavedPlaceSerializer(existing).data)
        if existing:
            existing.note = serializer.validated_data.get('note', '')
            existing.status = serializer.validated_data.get('status', SavedPlace.Status.WANT)
            existing.deleted_at = None
            existing.save()
            return Response(SavedPlaceSerializer(existing).data, status=status.HTTP_201_CREATED)

        saved = serializer.save(customer=request.user, place=place)
        return Response(
            SavedPlaceSerializer(saved).data,
            status=status.HTTP_201_CREATED,
        )

@api_view(['PATCH', 'DELETE'])
def saved_detail(request, pk):
    if not isinstance(request.user, Customer):
        raise PermissionDenied()

    saved = get_object_or_404(SavedPlace.objects, pk=pk, customer=request.user)

    if request.method == 'DELETE':
        saved.soft_delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    serializer = SavedPlaceSerializer(saved, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return Response(serializer.data)