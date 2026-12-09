from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from authentication.models import Customer, KategoriBarang, MitraReparasi

from .forms import MitraForm
from .models import Mitra


@require_GET
def get_mitra_list(request):
    is_authenticated = request.user.is_authenticated
    queryset = Mitra.objects.all().values('id', 'nama_toko', 'layanan', 'alamat', 'kontak')
    mitra_list = []
    for item in queryset:
        if not is_authenticated:
            item['kontak'] = ''
        mitra_list.append(item)
    return JsonResponse(mitra_list, safe=False)


@require_GET
def mitra_list_view(request):
    mitra_list = Mitra.objects.all()
    return render(request, 'mitra/mitra_list.html', {'mitra_list': mitra_list})


def _current_mitra_profile(request):
    """Return the legacy profile owned by the signed-in mitra account."""
    if getattr(request.user, 'role', None) != 'mitra':
        return None
    owner = Customer.objects.filter(username=request.user.username).first()
    if owner is None:
        return None
    return Mitra.objects.filter(user=owner).first()


def _sync_mobile_mitra(request, legacy_profile):
    """Sinkronkan perubahan profil Mitra legacy di website ke MitraReparasi."""
    mobile_mitra = MitraReparasi.objects.filter(username=request.user.username).first()
    if mobile_mitra is None:
        return

    valid_keys = set(KategoriBarang.values)
    layanan_list = []
    for item in str(legacy_profile.layanan or '').split(','):
        token = item.strip().lower()
        if token in valid_keys and token not in layanan_list:
            layanan_list.append(token)

    mobile_mitra.nama_usaha = legacy_profile.nama_toko
    mobile_mitra.alamat = legacy_profile.alamat
    mobile_mitra.no_hp = legacy_profile.kontak
    if layanan_list:
        mobile_mitra.layanan = layanan_list
    mobile_mitra.save(
        update_fields=['nama_usaha', 'alamat', 'no_hp', 'layanan']
    )


@login_required
@require_GET
def mitra_profile(request):
    if getattr(request.user, 'role', None) != 'mitra':
        return HttpResponseForbidden('Hanya akun Mitra yang dapat melihat profil ini.')
    profile = _current_mitra_profile(request)
    return render(request, 'mitra/mitra_profile.html', {
        'user_mitra_list': [profile] if profile else [],
    })


@login_required
@require_http_methods(['GET', 'POST'])
def create_mitra(request):
    if getattr(request.user, 'role', None) != 'mitra':
        return HttpResponseForbidden('Hanya akun Mitra yang dapat mengelola profil ini.')
    existing_mitra = _current_mitra_profile(request)
    if request.method == 'POST':
        form = MitraForm(request.POST, instance=existing_mitra)
        if form.is_valid():
            profile = form.save(commit=False)
            if existing_mitra is None:
                owner = Customer.objects.filter(username=request.user.username).first()
                if owner is None:
                    return HttpResponseForbidden('Profil akun Mitra tidak ditemukan.')
                profile.user = owner
            profile.save()
            _sync_mobile_mitra(request, profile)
            return redirect('mitra:mitra_profile')
    else:
        form = MitraForm(instance=existing_mitra)

    title = 'Edit Profil Mitra' if existing_mitra else 'Pendaftaran Mitra Baru'
    return render(request, 'mitra/mitra_form.html', {'form': form, 'title': title})


@login_required
@require_http_methods(['GET', 'POST'])
def update_mitra(request, id):
    if getattr(request.user, 'role', None) != 'mitra':
        return HttpResponseForbidden('Hanya akun Mitra yang dapat mengelola profil ini.')
    profile = get_object_or_404(Mitra, pk=id)
    if profile.user.username != request.user.username:
        return HttpResponseForbidden('Kamu hanya dapat mengubah profil milikmu.')
    return create_mitra(request)


@login_required
@require_POST
def delete_mitra(request, id):
    if getattr(request.user, 'role', None) != 'mitra':
        return HttpResponseForbidden('Hanya akun Mitra yang dapat mengelola profil ini.')
    profile = get_object_or_404(Mitra, pk=id)
    if profile.user.username != request.user.username:
        return HttpResponseForbidden('Kamu hanya dapat menghapus profil milikmu.')
    profile.delete()
    return redirect('mitra:mitra_profile')