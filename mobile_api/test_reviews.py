from django.urls import reverse
from rest_framework.test import APITestCase

from authentication.models import Customer, KategoriBarang, MitraReparasi
from repair.models import RepairRequest
from reviews.models import Review


class ReviewAPITests(APITestCase):

    @classmethod
    def setUpTestData(cls):
        cls.customer = Customer.objects.create(
            username='customer'
        )

        cls.other_customer = Customer.objects.create(
            username='customer-lain'
        )

        cls.mitra = MitraReparasi.objects.create(
            username='mitra',
            nama_usaha='Bengkel Gadget',
            alamat='Depok',
            latitude='-6.36',
            longitude='106.83',
            layanan=[KategoriBarang.GADGET]
        )

        cls.completed = RepairRequest.objects.create(
            customer=cls.customer,
            mitra=cls.mitra,
            category=KategoriBarang.GADGET,
            item_name='Laptop',
            description='Layar rusak'
        )

        cls.pending = RepairRequest.objects.create(
            customer=cls.customer,
            mitra=cls.mitra,
            category=KategoriBarang.GADGET,
            item_name='HP',
            description='Tidak bisa menyala'
        )

        cls.other_completed = RepairRequest.objects.create(
            customer=cls.other_customer,
            mitra=cls.mitra,
            category=KategoriBarang.GADGET,
            item_name='Tablet',
            description='Baterai rusak'
        )

        for repair in (cls.completed, cls.other_completed):
            repair.transition_to(
                RepairRequest.Status.ACCEPTED, cls.mitra
            )
            repair.transition_to(
                RepairRequest.Status.IN_PROGRESS, cls.mitra
            )
            repair.transition_to(
                RepairRequest.Status.COMPLETED, cls.mitra
            )

    # Test 1: Membuat review
    def test_create_review(self):
        self.client.force_authenticate(user=self.customer)

        url = reverse('mobile_api:reviews')

        response = self.client.post(url, {
            'repair_request': self.completed.pk,
            'rating': 5,
            'comment': 'Pelayanan bagus'
        }, format='json')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Review.objects.count(), 1)

    # Test 2: Review reparasi yang belum selesai
    def test_cannot_review_pending_repair(self):
        self.client.force_authenticate(user=self.customer)

        url = reverse('mobile_api:reviews')

        response = self.client.post(url, {
            'repair_request': self.pending.pk,
            'rating': 5,
            'comment': 'Bagus'
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Review.objects.count(), 0)

    # Test 3: Review reparasi milik orang lain
    def test_cannot_review_other_customer_repair(self):
        self.client.force_authenticate(user=self.customer)

        url = reverse('mobile_api:reviews')

        response = self.client.post(url, {
            'repair_request': self.other_completed.pk,
            'rating': 5,
            'comment': 'Bagus'
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Review.objects.count(), 0)

    # Test 4: Rating tidak valid
    def test_invalid_rating(self):
        self.client.force_authenticate(user=self.customer)

        url = reverse('mobile_api:reviews')

        response = self.client.post(url, {
            'repair_request': self.completed.pk,
            'rating': 6,
            'comment': 'Bagus'
        }, format='json')

        self.assertEqual(response.status_code, 400)

    # Test 5: Review ganda
    def test_duplicate_review(self):
        self.client.force_authenticate(user=self.customer)

        Review.objects.create(
            repair_request=self.completed,
            rating=5,
            comment='Review pertama'
        )

        url = reverse('mobile_api:reviews')

        response = self.client.post(url, {
            'repair_request': self.completed.pk,
            'rating': 4,
            'comment': 'Review kedua'
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Review.objects.count(), 1)

    # Test 6: Menampilkan daftar review
    def test_review_list(self):
        self.client.force_authenticate(user=self.customer)

        Review.objects.create(
            repair_request=self.completed,
            rating=5,
            comment='Review saya'
        )

        Review.objects.create(
            repair_request=self.other_completed,
            rating=4,
            comment='Review orang lain'
        )

        url = reverse('mobile_api:reviews')
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['results']), 1)

    # Test 7: Mengedit review
    def test_update_review(self):
        self.client.force_authenticate(user=self.customer)

        review = Review.objects.create(
            repair_request=self.completed,
            rating=5,
            comment='Bagus'
        )

        url = reverse(
            'mobile_api:review-detail',
            args=[review.pk]
        )

        response = self.client.patch(url, {
            'rating': 4,
            'comment': 'Cukup bagus'
        }, format='json')

        self.assertEqual(response.status_code, 200)

        review.refresh_from_db()

        self.assertEqual(review.rating, 4)
        self.assertEqual(review.comment, 'Cukup bagus')

    # Test 8: Menghapus review
    def test_delete_review(self):
        self.client.force_authenticate(user=self.customer)

        review = Review.objects.create(
            repair_request=self.completed,
            rating=5,
            comment='Bagus'
        )

        url = reverse(
            'mobile_api:review-detail',
            args=[review.pk]
        )

        response = self.client.delete(url)

        self.assertEqual(response.status_code, 204)
        self.assertEqual(Review.objects.count(), 0)

    # Test 9: Reparasi yang belum diulas
    def test_pending_reviews(self):
        self.client.force_authenticate(user=self.customer)

        url = reverse('mobile_api:pending-reviews')
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['results']), 1)

        self.assertEqual(
            response.data['results'][0]['id'],
            self.completed.pk
        )

    # Test 10: Menampilkan ulasan Mitra
    def test_mitra_reviews(self):
        Review.objects.create(
            repair_request=self.completed,
            rating=5,
            comment='Bagus'
        )

        Review.objects.create(
            repair_request=self.other_completed,
            rating=4,
            comment='Cukup bagus'
        )

        url = reverse(
            'mobile_api:mitra-reviews',
            args=[self.mitra.pk]
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['total_reviews'], 2)
        self.assertEqual(response.data['average_rating'], 4.5)