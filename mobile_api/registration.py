from django.contrib.auth import login
from django.db import IntegrityError, transaction
from django.middleware.csrf import get_token
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from authentication.forms import CustomerRegisterForm, MitraRegisterForm
from authentication.models import Customer, KategoriBarang
from mitra.models import Mitra

from .serializers import AccountSerializer

TERMS_VERSION = '1'
TERMS_SECTIONS = [
    {
        'title': 'Akun',
        'body': 'Gunakan informasi yang benar, jaga kerahasiaan kata sandi, '
                'dan gunakan akun sesuai peranmu.',
    },
    {
        'title': 'Permintaan reparasi',
        'body': 'Jelaskan kondisi barang seakurat mungkin. Customer dan Mitra '
                'menyepakati biaya, waktu pengerjaan, dan ketentuan layanan '
                'sebelum reparasi dimulai.',
    },
    {
        'title': 'Ulasan',
        'body': 'Tulis ulasan berdasarkan pengalamanmu sendiri. Jangan sertakan '
                'kata sandi, nomor identitas, atau informasi pribadi orang lain '
                'dalam deskripsi reparasi atau ulasan.',
    },
    {
        'title': 'Data akun dan reparasi',
        'body': 'bener.in menggunakan data akun untuk mengelola akses dan '
                'menampilkan riwayat reparasi. Mitra yang dipilih dapat melihat '
                'informasi permintaan yang ditujukan kepadanya. Nama usaha, '
                'alamat, lokasi, dan layanan Mitra tampil di pencarian. Kontak '
                'Mitra dapat dilihat oleh pengguna yang sudah masuk.',
    },
]


@api_view(['GET'])
@permission_classes([AllowAny])
def registration_terms(request):
    return Response({
        'version': TERMS_VERSION,
        'sections': TERMS_SECTIONS,
        'services': [{'id': key, 'label': label} for key, label in KategoriBarang.choices],
    }, headers={'Cache-Control': 'no-store'})


@method_decorator(csrf_protect, name='dispatch')
class RegisterView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]
    validate_only = False

    def post(self, request):
        if not isinstance(request.data, dict):
            raise ValidationError({'non_field_errors': ['Kirim data pendaftaran sebagai objek JSON.']})
        data = request.data
        if not self.validate_only:
            if data.get('accepted_terms') is not True:
                raise ValidationError({'accepted_terms': ['Setujui Syarat Penggunaan untuk mendaftar.']})
            if data.get('terms_version') != TERMS_VERSION:
                return Response(
                    {'terms_version': ['Syarat Penggunaan diperbarui. Baca dan setujui versi terbaru.']},
                    status=status.HTTP_409_CONFLICT,
                )

        role = data.get('role')
        if role not in ('customer', 'mitra'):
            raise ValidationError({'role': ['Pilih Customer atau Mitra Reparasi.']})
        is_mitra = role == 'mitra'
        form_class = MitraRegisterForm if is_mitra else CustomerRegisterForm
        form = form_class(data=data)
        if not form.is_valid():
            raise ValidationError(form.errors)
        if is_mitra:
            errors = {}
            for key, limit in [('latitude', 90), ('longitude', 180)]:
                if abs(form.cleaned_data[key]) > limit:
                    errors[key] = [f'Masukkan koordinat dari -{limit} sampai {limit}.']
            if errors:
                raise ValidationError(errors)

        if self.validate_only:
            return Response(status=status.HTTP_204_NO_CONTENT, headers={'Cache-Control': 'no-store'})

        try:
            with transaction.atomic():
                user = form.save(commit=False)
                user.registration_terms_version = TERMS_VERSION
                user.registration_terms_accepted_at = timezone.now()
                user.save()
                if is_mitra:
                    # The web business profile uses a Customer foreign key.
                    owner = Customer(
                        username=user.username, email=user.email,
                        nama_lengkap=user.nama_lengkap, no_hp=user.no_hp, alamat=user.alamat,
                    )
                    owner.set_unusable_password()
                    owner.save()
                    Mitra.objects.create(
                        user=owner, nama_toko=user.nama_usaha, layanan=', '.join(user.layanan),
                        alamat=user.alamat, kontak=user.no_hp,
                    )
        except IntegrityError:
            if Customer.objects.filter(username__iexact=form.cleaned_data['username']).exists():
                raise ValidationError({'username': ['Username ini sudah dipakai.']})
            raise

        backend = ('authentication.backends.MitraBackend' if is_mitra
                   else 'authentication.backends.CustomerBackend')
        login(request, user, backend=backend)
        return Response(
            {'user': AccountSerializer(user).data, 'csrf_token': get_token(request)},
            status=status.HTTP_201_CREATED,
            headers={'Cache-Control': 'no-store'},
        )
