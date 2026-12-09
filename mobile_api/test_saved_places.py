from django.urls import reverse
from rest_framework.test import APITestCase

from authentication.models import Customer, KategoriBarang, MitraReparasi
from locations.models import SavedPlace
from locations.services import place_for_mitra


class SavedPlaceListTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.customer = Customer.objects.create(username='customer')
        cls.other = Customer.objects.create(username='customer-lain')
        cls.mitra = MitraReparasi.objects.create(
            username='mitra',
            nama_usaha='Bengkel Gadget',
            no_hp='08000000001',
            alamat='Depok',
            latitude='-6.36',
            longitude='106.83',
            layanan=[KategoriBarang.GADGET],
        )
        place = place_for_mitra(cls.mitra)
        SavedPlace.objects.create(customer=cls.customer, place=place, note='bagus')
        SavedPlace.objects.create(customer=cls.other, place=place)
        cls.url = reverse('mobile_api:saved-places')

    def test_anonymous_is_rejected(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 403)

    def test_mitra_is_rejected(self):
        self.client.force_authenticate(user=self.mitra)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 403)

    def test_customer_sees_only_own_places(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['note'], 'bagus')

class SavedPlaceCreateTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.customer = Customer.objects.create(username='customer')
        cls.mitra = MitraReparasi.objects.create(
            username='mitra',
            nama_usaha='Bengkel Gadget',
            no_hp='08000000001',
            alamat='Depok',
            latitude='-6.36',
            longitude='106.83',
            layanan=[KategoriBarang.GADGET],
        )
        cls.url = reverse('mobile_api:saved-places')

    def test_customer_can_save_mitra(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.post(
            self.url, {'mitra_id': self.mitra.pk, 'note': 'dekat rumah'}, format='json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(SavedPlace.objects.filter(customer=self.customer).count(), 1)

    def test_saving_same_mitra_twice_does_not_crash(self):
        self.client.force_authenticate(user=self.customer)
        payload = {'mitra_id': self.mitra.pk}
        first = self.client.post(self.url, payload, format='json')
        second = self.client.post(self.url, payload, format='json')
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(SavedPlace.objects.filter(customer=self.customer).count(), 1)
        self.assertEqual(second.data['id'], first.data['id'])

    def test_mitra_cannot_save(self):
        self.client.force_authenticate(user=self.mitra)
        response = self.client.post(
            self.url, {'mitra_id': self.mitra.pk}, format='json',
        )
        self.assertEqual(response.status_code, 403)

    def test_missing_mitra_id_is_bad_request(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.post(self.url, {}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_unknown_mitra_is_not_found(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.post(
            self.url, {'mitra_id': 999999}, format='json',
        )
        self.assertEqual(response.status_code, 404)