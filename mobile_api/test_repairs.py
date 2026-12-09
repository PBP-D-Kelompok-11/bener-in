from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from django.db import IntegrityError, close_old_connections, connections, transaction
from django.test import Client, override_settings, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase, APITransactionTestCase

from authentication.models import Customer, MitraReparasi
from repair.models import RepairRequest, RepairStatusHistory


def repair_url(name='repairs', pk=None):
    return reverse(f'mobile_api:{name}', args=[] if pk is None else [pk])


def make_mitra(username, **kwargs):
    return MitraReparasi.objects.create_user(
        username=username, nama_usaha=username, alamat='Depok',
        latitude='-6.36', longitude='106.83', layanan=['gadget'], **kwargs,
    )


def payload(mitra):
    return {
        'category': 'gadget', 'mitra_id': mitra.pk,
        'item_name': 'Ponsel uji', 'description': 'Layar tidak menyala.',
    }


def make_repair(customer, mitra):
    return RepairRequest.objects.create(
        customer=customer, mitra=mitra,
        category='gadget', item_name='Ponsel uji', description='Layar tidak menyala.',
    )


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class RepairAPITests(APITestCase):
    password = 'repair-api-test-password'

    @classmethod
    def setUpTestData(cls):
        cls.customer = Customer.objects.create_user(
            pk=101, username='repair-customer', password=cls.password,
        )
        cls.other_customer = Customer.objects.create_user(username='other-customer')
        cls.mitra = make_mitra('repair-mitra', pk=101, password=cls.password)
        cls.other_mitra = make_mitra('other-mitra')
        cls.inactive_mitra = make_mitra('inactive-mitra', is_active=False)

    def setUp(self):
        self.client.force_authenticate(self.customer)

    def create(self, data=None, key=None, *, client=None):
        return (client or self.client).post(
            repair_url(), payload(self.mitra) if data is None else data,
            format='json', HTTP_IDEMPOTENCY_KEY=str(key or uuid4()),
        )

    def detail(self, repair):
        return self.client.get(repair_url('repair-detail', repair.pk))

    def transition(self, repair, expected, target, **fields):
        return self.client.post(
            repair_url('repair-transition', repair.pk),
            {'expected_status': expected, 'target_status': target, **fields}, format='json',
        )

    def test_create_uses_registered_discovery_id_and_model_history(self):
        nearby = self.client.get(
            repair_url('mitra-nearby'), {'lat': -6.36, 'lng': 106.83, 'category': 'gadget'},
        )
        ids = [partner['id'] for partner in nearby.data['results']]
        self.assertIn(self.mitra.pk, ids)
        self.assertNotIn(self.inactive_mitra.pk, ids)
        response = self.create({**payload(self.mitra), 'item_name': '  Ponsel uji  '})
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response['Cache-Control'], 'no-store')
        repair = RepairRequest.objects.get(pk=response.data['id'])
        self.assertEqual((repair.customer, repair.mitra), (self.customer, self.mitra))
        self.assertEqual(response.data['item_name'], 'Ponsel uji')
        self.assertEqual(response.data['status'], 'pending')
        self.assertEqual(response.data['allowed_actions'], ['edit', 'cancel'])
        self.assertEqual(response.data['allowed_transitions'], ['cancelled'])
        self.assertEqual(response.data['status_history'], [{
            'from_status': None, 'to_status': 'pending',
            'occurred_at': response.data['status_history'][0]['occurred_at'],
            'actor_role': 'customer', 'reason': '',
        }])
        self.assertEqual(repair.status_history.get().customer_actor, self.customer)

    def test_create_accepts_a_registered_active_fallback_partner(self):
        response = self.create({**payload(self.mitra), 'category': 'sepeda'})
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['category'], 'sepeda')

    def test_create_validation_and_managed_fields(self):
        self.assertEqual(
            set(self.create({}).data), {'category', 'mitra_id', 'item_name', 'description'},
        )
        for field, value in (
            ('category', 'unsupported'), ('item_name', ' '), ('item_name', 'a' * 151),
            ('description', ' '), ('mitra_id', self.inactive_mitra.pk),
            ('mitra_id', 9_000_001), ('mitra_id', 'osm:way:101'), ('mitra_id', 1.1),
            ('mitra_id', True), ('status', 'completed'), ('customer_id', self.other_customer.pk),
            ('actor_id', self.customer.pk), ('role', 'customer'),
        ):
            with self.subTest(field=field, value=value):
                response = self.create({**payload(self.mitra), field: value})
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn(field, response.data)
        self.assertFalse(RepairRequest.objects.exists())

    def test_create_requires_a_customer_and_idempotency_key(self):
        missing = self.client.post(repair_url(), payload(self.mitra), format='json')
        self.assertEqual(missing.status_code, 400)
        self.assertIn('idempotency_key', missing.data)
        self.assertEqual(self.create(key='bad-key').status_code, 400)
        for account in (self.mitra, None):
            with self.subTest(account=account):
                self.client.force_authenticate(account)
                self.assertEqual(self.create().status_code, 403)
        self.assertFalse(RepairRequest.objects.exists())

    def test_idempotency_is_per_customer_and_returns_the_existing_record(self):
        key = uuid4()
        first = self.create(key=key)
        second = self.create({**payload(self.mitra), 'item_name': 'Pengiriman ulang'}, key=key)
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(second.data['id'], first.data['id'])
        self.assertEqual(second.data['item_name'], first.data['item_name'])
        self.assertEqual(RepairRequest.objects.count(), 1)
        self.assertEqual(RepairStatusHistory.objects.count(), 1)
        self.client.force_authenticate(self.other_customer)
        separate = self.create(key=key)
        self.assertEqual(separate.status_code, 201)
        self.assertNotEqual(separate.data['id'], first.data['id'])

    def test_list_preserves_summary_limit_and_stable_order(self):
        timestamp = timezone.now()
        with patch('repair.models.timezone.now', return_value=timestamp):
            ids = [make_repair(self.customer, self.mitra).pk for _ in range(51)]
            make_repair(self.other_customer, self.mitra)
        response = self.client.get(repair_url())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data), {'results'})
        self.assertEqual([row['id'] for row in response.data['results']], list(reversed(ids[-50:])))
        self.assertEqual(set(response.data['results'][0]), {
            'id', 'category', 'item_name', 'description', 'status',
            'mitra_id', 'mitra_name', 'created_at', 'updated_at',
        })

    def test_paginated_list_finds_older_active_repairs_and_all_history(self):
        timestamp = timezone.now()
        with patch('repair.models.timezone.now', return_value=timestamp):
            pending = make_repair(self.customer, self.mitra)
            active = make_repair(self.customer, self.mitra)
            active.transition_to(RepairRequest.Status.ACCEPTED, self.mitra)
            completed = RepairRequest.objects.bulk_create([
                RepairRequest(
                    customer=self.customer, mitra=self.mitra, category='gadget',
                    item_name=f'Completed {i}', description='Fixture for pagination.',
                    status=RepairRequest.Status.COMPLETED,
                )
                for i in range(106)
            ])
            outsider = make_repair(self.other_customer, self.other_mitra)

        ids = [pending.pk, active.pk, *(row.pk for row in completed)]
        for account, active_ids, preview in (
            (self.customer, [active.pk, pending.pk], [active.pk, pending.pk]),
            (self.mitra, [active.pk], [pending.pk, active.pk]),
        ):
            with self.subTest(role=account.role):
                self.client.force_authenticate(account)
                overview = self.client.get(repair_url(), {'scope': 'all'}).data
                self.assertEqual(len(overview['results']), 50)
                self.assertEqual([row['id'] for row in overview['preview']], preview)
                if account == self.mitra:
                    self.assertEqual(overview['counts'], {'pending': 1, 'active': 1, 'history': 106})

                for scope, expected in (
                    ('all', ids[::-1]), ('history', ids[2:][::-1]),
                    ('active', active_ids), ('pending', [pending.pk]),
                ):
                    before = None
                    received = []
                    for _ in range(3):
                        params = {'scope': scope}
                        if before is not None:
                            params['before'] = before
                        response = self.client.get(repair_url(), params)
                        self.assertEqual(response.status_code, 200)
                        rows = response.data['results']
                        self.assertLessEqual(len(rows), 50)
                        received.extend(row['id'] for row in rows)
                        before = response.data['next_before']
                        if before is None:
                            break
                        self.assertEqual(before, rows[-1]['id'])
                    self.assertIsNone(before)
                    self.assertEqual(received, expected)

                for params in ({'before': outsider.pk}, {'before': -1}, {'scope': 'missing'}):
                    self.assertEqual(self.client.get(repair_url(), params).status_code, 400)

    def test_cursor_stays_stable_after_a_new_repair_or_anchor_status_change(self):
        timestamp = timezone.now()
        with patch('repair.models.timezone.now', return_value=timestamp):
            ids = [make_repair(self.customer, self.mitra).pk for _ in range(51)]
            first = self.client.get(repair_url(), {'scope': 'pending'}).data
            anchor = RepairRequest.objects.get(pk=first['next_before'])
            self.assertEqual(anchor.pk, ids[1])
            anchor.transition_to(RepairRequest.Status.ACCEPTED, self.mitra)
            make_repair(self.customer, self.mitra)

        second = self.client.get(repair_url(), {'scope': 'pending', 'before': anchor.pk})
        self.assertEqual(second.status_code, 200)
        self.assertEqual([row['id'] for row in second.data['results']], [ids[0]])
        self.assertIsNone(second.data['next_before'])

    def test_role_and_object_scope_with_overlapping_ids(self):
        self.assertEqual(self.customer.pk, self.mitra.pk)
        owned = make_repair(self.customer, self.other_mitra)
        assigned = make_repair(self.other_customer, self.mitra)
        for account, visible, hidden, actions in (
            (self.customer, owned, assigned, ['edit', 'cancel']),
            (self.mitra, assigned, owned, ['transition']),
        ):
            with self.subTest(role=account.role):
                self.client.force_authenticate(account)
                self.assertEqual(self.detail(hidden).status_code, 404)
                self.assertEqual(self.client.get(repair_url('repair-detail', 9_000_001)).status_code, 404)
                self.assertEqual(self.detail(visible).data['allowed_actions'], actions)
                self.assertEqual(
                    [row['id'] for row in self.client.get(repair_url()).data['results']],
                    [visible.pk],
                )
        self.assertEqual(self.detail(assigned).data['allowed_transitions'], ['accepted', 'rejected'])
        self.client.force_authenticate(self.inactive_mitra)
        self.assertEqual(self.client.get(repair_url()).status_code, 403)

    def test_history_keeps_timestamp_order_and_exposes_no_actor_ids(self):
        repair = make_repair(self.customer, self.mitra)
        timestamp = repair.status_history.get().occurred_at
        with patch('repair.models.timezone.now', return_value=timestamp):
            repair.transition_to('accepted', self.mitra)
            repair.transition_to('in_progress', self.mitra)
        history = self.detail(repair).data['status_history']
        self.assertEqual([event['to_status'] for event in history], ['pending', 'accepted', 'in_progress'])
        self.assertEqual([event['from_status'] for event in history], [None, 'pending', 'accepted'])
        self.assertEqual([event['actor_role'] for event in history], ['customer', 'mitra', 'mitra'])
        self.assertEqual(len({event['occurred_at'] for event in history}), 1)
        self.assertEqual(set(history[0]), {'from_status', 'to_status', 'occurred_at', 'actor_role', 'reason'})

    def test_legacy_detail_with_no_stored_events_has_an_empty_history(self):
        repair, = RepairRequest.objects.bulk_create([
            RepairRequest(
                customer=self.customer, mitra=self.mitra, category='gadget',
                item_name='Reparasi lama', description='Catatan lama.',
                status=RepairRequest.Status.COMPLETED,
            ),
        ])
        response = self.detail(repair)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status_history'], [])
        self.assertEqual(response.data['allowed_transitions'], [])

    def test_partial_pending_edit_preserves_omitted_fields_and_history(self):
        repair = make_repair(self.customer, self.mitra)
        url = repair_url('repair-detail', repair.pk)
        response = self.client.patch(url, {'item_name': '  Ponsel diperbarui '}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        repair.refresh_from_db()
        self.assertEqual(repair.item_name, 'Ponsel diperbarui')
        self.assertEqual(repair.description, 'Layar tidak menyala.')
        self.assertEqual(repair.status_history.count(), 1)
        for fields in ({'description': ' '}, {'category': 'sepeda'}, {'status': 'completed'},
                       {'customer_id': self.other_customer.pk}, {'mitra_id': self.other_mitra.pk}):
            with self.subTest(fields=fields):
                self.assertEqual(self.client.patch(url, fields, format='json').status_code, 400)
        for actor, code in ((self.other_customer, 404), (self.mitra, 403)):
            self.client.force_authenticate(actor)
            self.assertEqual(self.client.patch(url, {'item_name': 'Forbidden'}, format='json').status_code, code)
        repair.transition_to('accepted', self.mitra)
        self.client.force_authenticate(self.customer)
        stale = self.client.patch(url, {'item_name': 'Stale'}, format='json')
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.data['current_status'], 'accepted')
        repair.refresh_from_db()
        self.assertEqual(repair.item_name, 'Ponsel diperbarui')

    def test_cancellation_is_customer_only_and_does_not_delete_or_repeat(self):
        repair = make_repair(self.customer, self.mitra)
        url = repair_url('repair-cancel', repair.pk)
        for actor, code in ((self.other_customer, 404), (self.mitra, 403)):
            self.client.force_authenticate(actor)
            self.assertEqual(self.client.post(url, {}, format='json').status_code, code)
        self.client.force_authenticate(self.customer)
        response = self.client.post(url, {}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status'], 'cancelled')
        self.assertEqual(response.data['allowed_actions'], [])
        self.assertEqual(response.data['allowed_transitions'], [])
        self.assertEqual(response.data['status_history'][-1]['actor_role'], 'customer')
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 409)
        self.assertEqual(repair.status_history.count(), 2)
        accepted = make_repair(self.customer, self.mitra)
        accepted.transition_to('accepted', self.mitra)
        stale = self.client.post(repair_url('repair-cancel', accepted.pk), {}, format='json')
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.data['current_status'], 'accepted')

    def test_each_mitra_transition_uses_domain_history(self):
        self.client.force_authenticate(self.mitra)
        for sequence in (
            ('accepted', 'in_progress', 'completed'),
            ('rejected',),
            ('accepted', 'unable_to_repair'),
            ('accepted', 'in_progress', 'unable_to_repair'),
        ):
            with self.subTest(sequence=sequence):
                repair = make_repair(self.customer, self.mitra)
                previous = 'pending'
                for target in sequence:
                    response = self.transition(repair, previous, target, reason='  Kondisi barang uji  ')
                    self.assertEqual(response.status_code, 200, response.data)
                    self.assertEqual(response.data['status'], target)
                    event = response.data['status_history'][-1]
                    self.assertEqual((event['from_status'], event['to_status']), (previous, target))
                    self.assertEqual(event['actor_role'], 'mitra')
                    self.assertEqual(event['reason'], 'Kondisi barang uji')
                    previous = target
                self.assertEqual(response.data['allowed_actions'], [])
                self.assertEqual(response.data['allowed_transitions'], [])
                self.assertEqual(repair.status_history.count(), len(sequence) + 1)
                self.assertEqual(self.transition(repair, previous, 'accepted').status_code, 400)

    def test_illegal_and_stale_transitions_do_not_append_history(self):
        repair = make_repair(self.customer, self.mitra)
        self.assertEqual(self.transition(repair, 'pending', 'accepted').status_code, 403)
        self.client.force_authenticate(self.other_mitra)
        self.assertEqual(self.transition(repair, 'pending', 'accepted').status_code, 404)
        self.client.force_authenticate(self.mitra)
        for target in ('completed', 'cancelled', 'made_up'):
            self.assertEqual(self.transition(repair, 'pending', target).status_code, 400)
        for kwargs in ({}, {'reason': '  '}, {'reason': 'a' * 2001}):
            denied = self.transition(repair, 'pending', 'rejected', **kwargs)
            self.assertEqual(denied.status_code, 400)
            self.assertIn('reason', denied.data)
        self.assertEqual(repair.status_history.count(), 1)
        self.assertEqual(self.transition(repair, 'pending', 'accepted').status_code, 200)
        stale = self.transition(repair, 'pending', 'accepted')
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.data['current_status'], 'accepted')
        unable = self.transition(repair, 'accepted', 'unable_to_repair', reason=' ')
        self.assertEqual(unable.status_code, 400)
        self.assertIn('reason', unable.data)
        self.assertEqual(repair.status_history.count(), 2)

    def test_atomic_repair_and_status_on_history_write_failure(self):
        repair = make_repair(self.customer, self.mitra)
        with patch.object(RepairStatusHistory, 'save', side_effect=IntegrityError('internal failure')):
            failure = self.create()
            self.assertEqual(failure.status_code, 409)
            self.client.force_authenticate(self.mitra)
            transition = self.transition(repair, 'pending', 'accepted')
            self.assertEqual(transition.status_code, 409)
        self.assertNotIn('internal failure', str(transition.data))
        repair.refresh_from_db()
        self.assertEqual(repair.status, 'pending')
        self.assertEqual(RepairRequest.objects.count(), 1)
        self.assertEqual(repair.status_history.count(), 1)

    def test_session_csrf_on_unsafe_endpoints(self):
        repair = make_repair(self.customer, self.mitra)

        def sign_in(account):
            client = APIClient(enforce_csrf_checks=True)
            token = client.get(repair_url('csrf')).data['csrf_token']
            login = client.post(
                repair_url('login'), {'username': account.username, 'password': self.password},
                format='json', HTTP_X_CSRFTOKEN=token,
            )
            self.assertEqual(login.status_code, 200)
            self.assertEqual(login.data['user']['role'], account.role)
            return client, login.data['csrf_token']

        customer, customer_token = sign_in(self.customer)
        mitra, mitra_token = sign_in(self.mitra)
        for client, method, url, data in (
            (customer, customer.post, repair_url(), payload(self.mitra)),
            (customer, customer.patch, repair_url('repair-detail', repair.pk), {'item_name': 'Ganti'}),
            (customer, customer.post, repair_url('repair-cancel', repair.pk), {}),
            (mitra, mitra.post, repair_url('repair-transition', repair.pk),
             {'expected_status': 'pending', 'target_status': 'accepted'}),
        ):
            for headers in ({}, {'HTTP_X_CSRFTOKEN': 'invalid-token'}):
                denied = method(url, data, format='json', HTTP_IDEMPOTENCY_KEY=str(uuid4()), **headers)
                self.assertEqual(denied.status_code, 403, denied.data)
            self.assertIn('sessionid', client.cookies)
        self.assertEqual(self.create(client=customer).status_code, 403)
        self.assertEqual(customer.post(
            repair_url(), payload(self.mitra), format='json',
            HTTP_IDEMPOTENCY_KEY=str(uuid4()), HTTP_X_CSRFTOKEN=customer_token,
        ).status_code, 201)
        self.assertEqual(mitra.post(
            repair_url('repair-transition', repair.pk),
            {'expected_status': 'pending', 'target_status': 'accepted'},
            format='json', HTTP_X_CSRFTOKEN=mitra_token,
        ).status_code, 200)

    def test_web_and_api_use_the_same_records_and_history(self):
        api_repair = self.create().data['id']
        web = Client()
        web.force_login(self.customer, backend='authentication.backends.CustomerBackend')
        self.assertContains(web.get(reverse('repair:list')), 'Ponsel uji')
        form = web.get(reverse('repair:create'))
        created = web.post(reverse('repair:create'), {
            **payload(self.mitra), 'mitra': self.mitra.pk, 'item_name': 'Dari web',
            'submission_token': form.context['token'],
        })
        self.assertEqual(created.status_code, 302)
        web_id = RepairRequest.objects.get(item_name='Dari web').pk
        self.assertEqual(self.client.get(repair_url('repair-detail', web_id)).data['status'], 'pending')
        self.client.force_authenticate(self.mitra)
        self.assertEqual(self.transition(RepairRequest(pk=api_repair), 'pending', 'accepted').status_code, 200)
        self.assertEqual(web.get(reverse('repair:detail', args=[api_repair])).context['repair'].status, 'accepted')
        web.force_login(self.mitra, backend='authentication.backends.MitraBackend')
        changed = web.post(reverse('repair:mitra_transition', args=[web_id]), {
            'expected_status': 'pending', 'to_status': 'rejected', 'reason': 'Suku cadang habis',
        })
        self.assertEqual(changed.status_code, 302)
        self.client.force_authenticate(self.customer)
        event = self.client.get(repair_url('repair-detail', web_id)).data['status_history'][-1]
        self.assertEqual((event['to_status'], event['reason']), ('rejected', 'Suku cadang habis'))

    def test_only_completed_api_repair_is_counted_and_reviewable_once(self):
        finished, pending, cancelled, rejected, unable = [
            RepairRequest(pk=self.create().data['id']) for _ in range(5)
        ]
        self.assertEqual(
            self.client.post(repair_url('repair-cancel', cancelled.pk), {}, format='json').status_code, 200,
        )
        self.client.force_authenticate(self.mitra)
        for repair, before, target, reason in (
            (finished, 'pending', 'accepted', ''),
            (finished, 'accepted', 'in_progress', ''),
            (finished, 'in_progress', 'completed', ''),
            (rejected, 'pending', 'rejected', 'Di luar layanan'),
            (unable, 'pending', 'accepted', ''),
            (unable, 'accepted', 'unable_to_repair', 'Komponen tidak tersedia'),
        ):
            self.assertEqual(self.transition(repair, before, target, reason=reason).status_code, 200)
        self.client.force_authenticate(self.other_customer)
        self.assertEqual(self.client.get(repair_url('impact')).data['saved_count'], 0)
        self.assertEqual(self.client.get(repair_url('pending-reviews')).data['results'], [])
        self.assertEqual(self.client.post(
            repair_url('reviews'), {'repair_request': finished.pk, 'rating': 5}, format='json',
        ).status_code, 400)
        self.client.force_authenticate(self.customer)
        self.assertEqual(self.client.get(repair_url('impact')).data['saved_count'], 1)
        self.assertEqual(
            [row['id'] for row in self.client.get(repair_url('pending-reviews')).data['results']],
            [finished.pk],
        )
        for repair, expected in (
            (pending, 400), (cancelled, 400), (rejected, 400), (unable, 400),
            (finished, 201), (finished, 400),
        ):
            response = self.client.post(
                repair_url('reviews'), {'repair_request': repair.pk, 'rating': 5}, format='json',
            )
            self.assertEqual(response.status_code, expected, response.data)
        self.assertEqual(self.client.get(repair_url('pending-reviews')).data['results'], [])

    def test_unsupported_methods_return_405(self):
        repair = make_repair(self.customer, self.mitra)
        self.assertEqual(self.client.delete(repair_url('repair-detail', repair.pk)).status_code, 405)
        self.assertEqual(self.client.get(repair_url('repair-cancel', repair.pk)).status_code, 405)
        self.assertEqual(self.client.get(repair_url('repair-transition', repair.pk)).status_code, 405)


@skipUnlessDBFeature('has_select_for_update')
class RepairConcurrencyTests(APITransactionTestCase):
    def setUp(self):
        self.customer = Customer.objects.create_user(username='race-customer')
        self.mitra = make_mitra('race-mitra')
        self.repair = make_repair(self.customer, self.mitra)

    def race(self, *writes):
        barrier = Barrier(len(writes), timeout=10)

        def submit(write):
            actor, route, data, headers = write
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(actor)
                barrier.wait()
                return client.post(route, data, format='json', **headers).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(writes)) as pool:
            futures = [pool.submit(submit, write) for write in writes]
            return sorted(future.result(timeout=20) for future in futures)

    def transition_write(self, target):
        return (
            self.mitra, repair_url('repair-transition', self.repair.pk),
            {'expected_status': 'pending', 'target_status': target, 'reason': 'Uji konkurensi'}, {},
        )

    def test_concurrent_accept_and_reject_serialize(self):
        statuses = self.race(self.transition_write('accepted'), self.transition_write('rejected'))
        self.assertEqual(statuses, [200, 409])
        self.repair.refresh_from_db()
        self.assertIn(self.repair.status, ('accepted', 'rejected'))
        self.assertEqual(self.repair.status_history.count(), 2)

    def test_concurrent_cancel_and_accept_serialize(self):
        cancel = (self.customer, repair_url('repair-cancel', self.repair.pk), {}, {})
        self.assertEqual(self.race(cancel, self.transition_write('accepted')), [200, 409])
        self.repair.refresh_from_db()
        self.assertIn(self.repair.status, ('accepted', 'cancelled'))
        self.assertEqual(self.repair.status_history.count(), 2)

    def test_concurrent_duplicate_create_uses_one_record_and_event(self):
        request = (
            self.customer, repair_url(), payload(self.mitra),
            {'HTTP_IDEMPOTENCY_KEY': str(uuid4())},
        )
        self.assertEqual(self.race(request, request), [200, 201])
        self.assertEqual(RepairRequest.objects.count(), 2)
        self.assertEqual(RepairStatusHistory.objects.count(), 2)

    def test_pending_edit_cannot_overwrite_a_competing_accept(self):
        attempting = Event()

        def edit():
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(self.customer)
                attempting.set()
                return client.patch(
                    repair_url('repair-detail', self.repair.pk),
                    {'item_name': 'Stale edit'}, format='json',
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                locked = RepairRequest.objects.select_for_update().get(pk=self.repair.pk)
                future = pool.submit(edit)
                self.assertTrue(attempting.wait(5))
                locked.transition_to('accepted', self.mitra)
            self.assertEqual(future.result(timeout=20), 409)
        self.repair.refresh_from_db()
        self.assertEqual((self.repair.status, self.repair.item_name), ('accepted', 'Ponsel uji'))
        self.assertEqual(self.repair.status_history.count(), 2)
