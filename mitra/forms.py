from django import forms
from authentication.models import KategoriBarang
from .models import Mitra


class MitraForm(forms.ModelForm):
    layanan = forms.MultipleChoiceField(
        choices=KategoriBarang.choices,
        widget=forms.CheckboxSelectMultiple,
        label='Layanan Reparasi',
        error_messages={
            'required': 'Pilih minimal satu kategori layanan reparasi.',
            'invalid_choice': 'Kategori layanan tidak valid.',
        },
    )

    class Meta:
        model = Mitra
        fields = ['nama_toko', 'layanan', 'alamat', 'kontak']
        widgets = {
            'nama_toko': forms.TextInput(attrs={
                'class': 'form-input-custom',
                'placeholder': 'Contoh: Benerin Laptop & HP Depok',
            }),
            'alamat': forms.Textarea(attrs={
                'class': 'form-input-custom',
                'rows': 3,
                'placeholder': 'Contoh: Jl. Margonda Raya No. 123, Beji, Kota Depok, Jawa Barat',
            }),
            'kontak': forms.TextInput(attrs={
                'class': 'form-input-custom',
                'placeholder': 'Contoh: 081234567890',
            }),
        }
        labels = {
            'nama_toko': 'Nama Toko',
            'alamat': 'Alamat Lengkap Toko',
            'kontak': 'Nomor Kontak / WhatsApp',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk and self.instance.layanan:
            valid_keys = set(KategoriBarang.values)
            existing = [
                item.strip().lower()
                for item in str(self.instance.layanan).split(',')
                if item.strip().lower() in valid_keys
            ]
            if existing:
                self.initial['layanan'] = existing

    def clean_layanan(self):
        selected = self.cleaned_data.get('layanan') or []
        valid_keys = set(KategoriBarang.values)
        cleaned = []
        for item in selected:
            if item not in valid_keys:
                raise forms.ValidationError(f'Kategori layanan tidak valid: {item}')
            if item not in cleaned:
                cleaned.append(item)
        if not cleaned:
            raise forms.ValidationError('Pilih minimal satu kategori layanan reparasi.')
        return ', '.join(cleaned)