from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from authentication.models import Customer
from locations.models import SavedPlace
from locations.serializers import SavedPlaceSerializer


@api_view(['GET'])
def saved_list(request):
    if not isinstance(request.user, Customer):
        raise PermissionDenied()

    items = SavedPlace.objects.filter(customer=request.user)
    return Response({'results': SavedPlaceSerializer(items, many=True).data})