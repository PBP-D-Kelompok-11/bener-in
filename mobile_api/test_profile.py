import base64

from django.urls import reverse
from rest_framework.test import APITestCase

from authentication.models import Customer, MitraReparasi


class ProfileTests(APITestCase):
    def setUp(self):
        self.url = reverse('mobile_api:my-profile')
        self.customer = Customer.objects.create_user(
            username='customer-profile', password='Long-Valid-Password-902',
            nama_lengkap='Customer', no_hp='08123', alamat='Depok',
        )
        self.mitra = MitraReparasi.objects.create_user(
            username='mitra-profile', password='Long-Valid-Password-902',
            nama_lengkap='Mitra', no_hp='08456', alamat='Depok',
            nama_usaha='Bengkel', latitude='-6.36', longitude='106.83',
        )

    def test_customer_edits_only_own_profile_and_photo(self):
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_authenticate(user=self.customer)
        photo = b'\xff\xd8\xff' + b'photo-bytes'
        response = self.client.patch(self.url, {
            'nama_lengkap': 'Nama Baru', 'email': 'baru@example.com',
            'no_hp': '08999', 'alamat': 'Bogor',
            'photo_base64': base64.b64encode(photo).decode(),
            'id': self.mitra.pk, 'role': 'mitra',
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.customer.refresh_from_db()
        self.mitra.refresh_from_db()
        self.assertEqual(self.customer.nama_lengkap, 'Nama Baru')
        self.assertEqual(self.customer.email, 'baru@example.com')
        self.assertEqual(bytes(self.customer.photo_data), photo)
        self.assertEqual(self.mitra.nama_lengkap, 'Mitra')
        self.assertEqual(response.data['role'], 'customer')
        self.assertEqual(response.data['photo_base64'], base64.b64encode(photo).decode())
        self.client.patch(self.url, {
            'nama_lengkap': 'Nama Baru', 'no_hp': '08999', 'alamat': 'Bogor',
            'photo_base64': None,
        }, format='json')
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.photo_data)

    def test_mitra_address_requires_updated_coordinates(self):
        self.client.force_authenticate(user=self.mitra)
        payload = {'nama_lengkap': 'Mitra', 'no_hp': '08456', 'alamat': 'Bogor'}
        response = self.client.patch(self.url, payload, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('alamat', response.data)
        response = self.client.patch(self.url, {
            **payload, 'latitude': '-6.60', 'longitude': '106.80',
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.mitra.refresh_from_db()
        self.assertEqual(self.mitra.alamat, 'Bogor')
        self.assertEqual(str(self.mitra.latitude), '-6.600000')
        self.assertEqual(self.client.get(self.url).data['role'], 'mitra')

    def test_rejects_bad_photo_and_email(self):
        self.client.force_authenticate(user=self.customer)
        payload = {'nama_lengkap': 'Customer', 'no_hp': '08123', 'alamat': 'Depok'}
        self.assertIn('photo_base64', self.client.patch(self.url, {
            **payload, 'photo_base64': base64.b64encode(b'plain text').decode(),
        }, format='json').data)
        self.assertIn('email', self.client.patch(self.url, {
            **payload, 'email': 'invalid',
        }, format='json').data)
