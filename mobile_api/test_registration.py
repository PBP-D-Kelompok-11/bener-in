from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from authentication.models import Customer, MitraReparasi


class MobileRegistrationTests(APITestCase):
    def setUp(self):
        self.client = APIClient(enforce_csrf_checks=True)
        self.url = reverse('mobile_api:register')
        self.terms = self.client.get(reverse('mobile_api:registration-terms')).json()
        self.password = 'Reparasi-dengan-Granat-Buah2046'
        self.payload = {
            'role': 'customer',
            'username': 'customer-baru',
            'nama_lengkap': 'Customer Baru',
            'no_hp': '08000000001',
            'password1': self.password,
            'password2': self.password,
            'accepted_terms': True,
            'terms_version': self.terms['version'],
        }

    def csrf(self):
        return self.client.get(reverse('mobile_api:csrf')).json()['csrf_token']

    def submit(self, **fields):
        return self.client.post(
            self.url, {**self.payload, **fields}, format='json', HTTP_X_CSRFTOKEN=self.csrf(),
        )

    def test_customer_registers_with_consent_and_receives_a_session(self):
        response = self.submit()
        self.assertEqual(response.status_code, 201, response.data)
        customer = Customer.objects.get(username=self.payload['username'])
        self.assertEqual(customer.registration_terms_version, self.terms['version'])
        self.assertIsNotNone(customer.registration_terms_accepted_at)
        self.assertTrue(customer.check_password(self.password))
        self.assertEqual(self.client.get(reverse('mobile_api:me')).data['role'], 'customer')
        self.assertEqual(self.client.get(reverse('mobile_api:my-mitra-profile')).status_code, 403)
        logout = self.client.post(
            reverse('mobile_api:logout'), {}, format='json',
            HTTP_X_CSRFTOKEN=response.data['csrf_token'],
        )
        self.assertEqual(logout.status_code, 204)
        self.assertEqual(self.client.get(reverse('mobile_api:me')).status_code, 403)

    def test_registration_requires_csrf_strict_consent_and_current_version(self):
        self.assertEqual(self.client.post(self.url, self.payload, format='json').status_code, 403)
        for acceptance in ('true', False, 1, None):
            with self.subTest(acceptance=acceptance):
                response = self.submit(accepted_terms=acceptance)
                self.assertEqual(response.status_code, 400)
                self.assertIn('accepted_terms', response.data)
        self.assertEqual(self.submit(terms_version='old').status_code, 409)
        self.assertFalse(Customer.objects.filter(username=self.payload['username']).exists())

    def test_validate_registration_checks_fields_without_consent_or_a_session(self):
        endpoint = reverse('mobile_api:validate-registration')
        details = {key: value for key, value in self.payload.items()
                   if key not in ('accepted_terms', 'terms_version')}
        self.assertEqual(self.client.post(endpoint, details, format='json').status_code, 403)

        Customer.objects.create(username='sudah-dipakai')
        rejected = self.client.post(
            endpoint,
            {**details, 'username': 'Sudah-Dipakai', 'password1': '123', 'password2': '123'},
            format='json', HTTP_X_CSRFTOKEN=self.csrf(),
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('username', rejected.data)
        self.assertIn('password1', rejected.data)

        checked = self.client.post(
            endpoint, details, format='json', HTTP_X_CSRFTOKEN=self.csrf(),
        )
        self.assertEqual(checked.status_code, 204)
        self.assertNotIn('sessionid', self.client.cookies)
        self.assertFalse(Customer.objects.filter(username=details['username']).exists())
        denied = self.submit(accepted_terms=False)
        self.assertEqual(denied.status_code, 400)
        self.assertFalse(Customer.objects.filter(username=details['username']).exists())

    def test_mitra_profile_uses_session_identity_and_permissions(self):
        fields = {
            'role': 'mitra', 'username': 'mitra-baru', 'nama_usaha': 'Reparasi Baru',
            'alamat': 'Depok', 'layanan': ['gadget'], 'latitude': '-6.36', 'longitude': '106.83',
        }
        self.assertIn('latitude', self.submit(**{**fields, 'latitude': '91'}).data)
        response = self.submit(**fields)
        self.assertEqual(response.status_code, 201, response.data)
        partner = MitraReparasi.objects.get(username=fields['username'])
        self.assertEqual(partner.registration_terms_version, self.terms['version'])
        self.assertIsNotNone(partner.registration_terms_accepted_at)
        self.assertFalse(Customer.objects.get(username=partner.username).has_usable_password())
        self.assertEqual(self.client.get(reverse('mobile_api:me')).data['role'], 'mitra')
        self.assertEqual(self.client.get(reverse('mobile_api:impact')).status_code, 403)
        profile = reverse('mobile_api:my-mitra-profile')
        other = MitraReparasi.objects.create(
            username='lain', nama_usaha='Usaha Lain', latitude=0, longitude=0,
        )
        updated = self.client.patch(
            profile, {'name': 'Usaha Diperbarui', 'id': other.pk}, format='json',
            HTTP_X_CSRFTOKEN=response.data['csrf_token'],
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data['id'], partner.pk)
        other.refresh_from_db()
        self.assertEqual(other.nama_usaha, 'Usaha Lain')
        self.assertIn('username', self.submit(username='MITRA-BARU').data)
