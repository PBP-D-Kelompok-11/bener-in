"""Read and update the signed-in user's own profile."""
import base64
import binascii

from django.db import transaction
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from authentication.models import Customer, MitraReparasi
from mitra.models import Mitra


class ProfileUpdateSerializer(serializers.Serializer):
    nama_lengkap = serializers.CharField(max_length=150)
    email = serializers.EmailField(allow_blank=True, required=False)
    no_hp = serializers.CharField(max_length=20)
    alamat = serializers.CharField(allow_blank=True)
    latitude = serializers.DecimalField(max_digits=9, decimal_places=6, required=False)
    longitude = serializers.DecimalField(max_digits=9, decimal_places=6, required=False)
    photo_base64 = serializers.CharField(allow_null=True, required=False, allow_blank=False)

    def validate(self, data):
        user = self.context['request'].user
        if isinstance(user, MitraReparasi):
            if not data.get('alamat', user.alamat).strip():
                raise serializers.ValidationError({'alamat': 'Alamat usaha wajib diisi.'})
            if ('alamat' in data and data['alamat'] != user.alamat and
                    not {'latitude', 'longitude'} <= data.keys()):
                raise serializers.ValidationError({'alamat': 'Konfirmasi lokasi usaha pada peta atau hasil pencarian.'})
            if ('latitude' in data) != ('longitude' in data):
                raise serializers.ValidationError({'alamat': 'Koordinat usaha harus lengkap.'})
            for key, limit in (('latitude', 90), ('longitude', 180)):
                if key in data and abs(data[key]) > limit:
                    raise serializers.ValidationError({key: f'Koordinat harus dalam rentang -{limit} sampai {limit}.'})
        else:
            for key in ('latitude', 'longitude'):
                if key in data:
                    raise serializers.ValidationError({key: 'Koordinat hanya untuk Mitra.'})
        if 'photo_base64' in data and data['photo_base64'] is not None:
            encoded = data['photo_base64']
            if len(encoded) > 1_400_000:
                raise serializers.ValidationError({'photo_base64': 'Foto maksimal 1 MB.'})
            try:
                photo = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):
                raise serializers.ValidationError({'photo_base64': 'Foto tidak valid.'})
            if len(photo) > 1_048_576:
                raise serializers.ValidationError({'photo_base64': 'Foto maksimal 1 MB.'})
            if photo.startswith(b'\xff\xd8\xff'):
                data['photo_mime'] = 'image/jpeg'
            elif photo.startswith(b'\x89PNG\r\n\x1a\n'):
                data['photo_mime'] = 'image/png'
            else:
                raise serializers.ValidationError({'photo_base64': 'Gunakan foto JPEG atau PNG.'})
            data['photo_data'] = photo
        return data


def _profile(user):
    return {
        'id': user.pk, 'role': user.role, 'username': user.username,
        'nama_lengkap': user.nama_lengkap, 'email': user.email,
        'no_hp': user.no_hp, 'alamat': user.alamat,
        'latitude': float(user.latitude) if isinstance(user, MitraReparasi) else None,
        'longitude': float(user.longitude) if isinstance(user, MitraReparasi) else None,
        'photo_base64': base64.b64encode(user.photo_data).decode() if user.photo_data else None,
        'photo_mime': user.photo_mime if user.photo_data else None,
    }


@api_view(['GET', 'PATCH'])
def my_profile(request):
    user = request.user
    if not isinstance(user, (Customer, MitraReparasi)):
        return Response({'detail': 'Akun tidak didukung.'}, status=403)
    if request.method == 'PATCH':
        form = ProfileUpdateSerializer(data=request.data, context={'request': request})
        form.is_valid(raise_exception=True)
        data = form.validated_data
        with transaction.atomic():
            for key in ('nama_lengkap', 'email', 'no_hp', 'alamat', 'latitude', 'longitude'):
                if key in data:
                    setattr(user, key, data[key])
            if 'photo_base64' in data:
                user.photo_data = data.get('photo_data', b'')
                user.photo_mime = data.get('photo_mime', '')
            user.save()
            if isinstance(user, MitraReparasi):
                Customer.objects.filter(
                    username=user.username, password__startswith='!'
                ).update(
                    nama_lengkap=user.nama_lengkap, email=user.email,
                    no_hp=user.no_hp, alamat=user.alamat,
                )
                Mitra.objects.filter(user__username=user.username).update(
                    alamat=user.alamat, kontak=user.no_hp,
                )
    return Response(_profile(user), headers={'Cache-Control': 'no-store'})
