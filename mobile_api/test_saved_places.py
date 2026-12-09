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