from unittest.mock import patch

from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APITestCase


class RegistrationGeocodeTests(APITestCase):
    def setUp(self):
        cache.clear()

    @patch('mobile_api.geocode.urllib.request.urlopen')
    def test_search_returns_candidates_and_caches_repeat_query(self, fetch):
        fetch.return_value.__enter__.return_value.read.return_value = (
            b'[{"display_name":"Jalan Melati, Depok","lat":"-6.36","lon":"106.83"}]'
        )
        url = reverse('mobile_api:address-search')
        first = self.client.get(url, {'q': 'Jalan Melati Depok'})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data['results'][0]['lat'], -6.36)
        second = self.client.get(url, {'q': 'Jalan Melati Depok'})
        self.assertEqual(second.data, first.data)
        fetch.assert_called_once()

    @patch('mobile_api.geocode.reverse_geocode', return_value='Jalan Melati, Depok')
    def test_pin_uses_existing_reverse_lookup(self, lookup):
        response = self.client.get(reverse('mobile_api:pin-address'), {
            'lat': '-6.36', 'lng': '106.83',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['address'], 'Jalan Melati, Depok')
        lookup.assert_called_once_with('-6.36', '106.83')
