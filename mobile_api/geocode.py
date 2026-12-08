"""Address lookup for the Mitra registration form."""
import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request

from django.core.cache import cache
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from locations.services import USER_AGENT, reverse_geocode, AddressNotFound, GeocodeUnavailable


@api_view(['GET'])
@permission_classes([AllowAny])
def search_address(request):
    query = request.query_params.get('q', '').strip()
    if len(query) < 5 or len(query) > 200:
        return Response({'detail': 'Masukkan alamat minimal 5 karakter.'}, status=400)
    cache_key = 'registration-address:' + hashlib.sha256(query.casefold().encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return Response({'results': cached})
    # One global lease protects the shared public Nominatim quota.
    if not cache.add('registration-nominatim-lease', 1, timeout=1):
        return Response({'detail': 'Tunggu sebentar sebelum mencari lagi.'}, status=429)
    url = 'https://nominatim.openstreetmap.org/search?' + urllib.parse.urlencode({
        'q': query, 'format': 'jsonv2', 'limit': 5, 'countrycodes': 'id',
        'accept-language': 'id',
    })
    try:
        req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
        with urllib.request.urlopen(req, timeout=10) as response:
            raw = json.load(response)
        results = [
            {'address': row['display_name'], 'lat': float(row['lat']), 'lng': float(row['lon'])}
            for row in raw if isinstance(row, dict)
            and all(key in row for key in ('display_name', 'lat', 'lon'))
        ]
    except (urllib.error.URLError, OSError, ValueError, TypeError, KeyError):
        return Response({'detail': 'Pencarian alamat belum tersedia. Coba lagi.'}, status=503)
    cache.set(cache_key, results, 86400)
    return Response({'results': results})


@api_view(['GET'])
@permission_classes([AllowAny])
def pin_address(request):
    lat = request.query_params.get('lat')
    lng = request.query_params.get('lng')
    try:
        address = reverse_geocode(lat, lng)
    except ValueError:
        return Response({'detail': 'Koordinat tidak valid.'}, status=400)
    except AddressNotFound:
        return Response({'detail': 'Alamat di titik ini tidak ditemukan.'}, status=404)
    except GeocodeUnavailable:
        return Response({'detail': 'Alamat belum dapat dicari. Coba lagi.'}, status=503)
    return Response({'address': address, 'lat': float(lat), 'lng': float(lng)})
