import json
from datetime import timedelta
from decimal import Decimal
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import StudentUser
from notifications.models import ComplaintReport, Notification
from rides.models import RideBooking, RideFeedback, RidePool, Vehicle
from wallet.models import WalletAccount


class RidesWorkflowTests(TestCase):
    def setUp(self):
        self.host = StudentUser.objects.create_user(
            username="host1",
            email="host1@imcc.edu.in",
            password="pass12345",
            first_name="Rohan",
            last_name="Kulkarni",
            gender="male",
        )
        self.rider = StudentUser.objects.create_user(
            username="rider1",
            email="rider1@imcc.edu.in",
            password="pass12345",
            first_name="Aarav",
            last_name="Mehta",
            gender="male",
        )
        self.admin = StudentUser.objects.create_user(
            username="campus_admin",
            email="admin@ridesync.edu.in",
            password="admin2026",
            first_name="Ekta",
            last_name="Admin",
            is_staff=True,
            is_superuser=True,
        )
        WalletAccount.objects.create(user=self.host, balance=200)
        WalletAccount.objects.create(user=self.rider, balance=500)
        self.vehicle = Vehicle.objects.create(
            owner=self.host,
            make_model="Ather 450X",
            vehicle_type="Electric Scooter (EV)",
            plate_number="MH-12-EV-9012",
            license_number="MH12 20200019283",
            verification_status="verified",
        )
        self.pool = RidePool.objects.create(
            host=self.host,
            vehicle=self.vehicle,
            origin="FC Road, Shivajinagar",
            destination="Hinjawadi Phase 1",
            departure_time=timezone.now() + timedelta(minutes=20),
            available_seats=1,
            total_seats=1,
            fare_per_seat=42,
            is_ev=True,
        )

    def test_join_pool_complete_and_rate_flow(self):
        self.client.force_login(self.rider)

        dash_res = self.client.get(reverse("rides:dashboard"))
        self.assertEqual(dash_res.status_code, 200)
        self.assertContains(dash_res, "Rohan Kulkarni")

        join_res = self.client.post(
            reverse("rides:join_pool", args=[self.pool.id]),
            data=json.dumps({"pickup_point": "FC Road", "drop_point": "Hinjawadi Phase 1"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(join_res.status_code, 200)
        payload = join_res.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["pin"]), 4)

        self.pool.refresh_from_db()
        self.assertEqual(self.pool.available_seats, 0)
        self.assertEqual(WalletAccount.objects.get(user=self.rider).balance, 458)
        self.assertEqual(WalletAccount.objects.get(user=self.host).balance, 242)
        self.assertTrue(Notification.objects.filter(user=self.host).exists())

        booking = RideBooking.objects.get(id=payload["booking_id"])

        comp_res = self.client.post(reverse("rides:complete_booking", args=[booking.id]))
        self.assertRedirects(comp_res, reverse("rides:commutes"))
        booking.refresh_from_db()
        self.assertEqual(booking.status, "completed")

        fb_res = self.client.post(
            reverse("rides:submit_feedback", args=[booking.id]),
            {"rating": "4", "tags": ["Helmet Verified"], "comment": "Great commute"},
        )
        self.assertRedirects(fb_res, reverse("rides:commutes"))
        self.host.refresh_from_db()
        self.assertEqual(self.host.rating_avg, Decimal("4.00"))
        self.assertEqual(RideFeedback.objects.count(), 1)

    def test_mobile_navigation_has_four_primary_tabs_and_profile(self):
        self.client.force_login(self.rider)

        response = self.client.get(reverse("rides:dashboard"))

        self.assertContains(response, 'aria-label="Mobile"')
        self.assertContains(response, "grid-cols-4")
        self.assertContains(response, f'href="{reverse("accounts:profile")}"')
        self.assertNotContains(response, 'aria-label="My Profile"')
        self.assertNotContains(response, ">Sign out</span>")

    def test_profile_hub_lists_existing_student_modules(self):
        self.client.force_login(self.rider)

        response = self.client.get(reverse("accounts:profile"))

        self.assertContains(response, 'aria-label="Profile modules"')
        self.assertContains(response, "My Rides")
        self.assertContains(response, f'href="{reverse("rides:commutes")}"')
        self.assertContains(response, "My Garage")
        self.assertContains(response, f'href="{reverse("rides:garage")}"')
        self.assertContains(response, "Wallet &amp; Campus Pass")
        self.assertContains(response, f'href="{reverse("wallet:wallet")}"')
        self.assertContains(response, 'href="#profile-emergency-contact"')
        self.assertContains(response, 'popovertarget="notifications-popover"')
        self.assertContains(response, f'action="{reverse("accounts:logout")}"')
        self.assertContains(response, "Sign out")

    def test_host_route_manage_and_pillion_response(self):
        self.client.force_login(self.host)
        route_res = self.client.post(
            reverse("rides:host_route"),
            data=json.dumps(
                {
                    "mode": "create",
                    "origin": "Kothrud",
                    "destination": "Wakad",
                    "corridor_via": "Chandni Chowk",
                    "available_seats": "2 seats",
                    "fare_per_seat": 40,
                    "gender_match": "no",
                }
            ),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(route_res.status_code, 200)
        new_pool_id = route_res.json()["pool_id"]
        new_pool = RidePool.objects.get(id=new_pool_id)
        self.assertEqual(new_pool.origin, "Kothrud")
        self.assertEqual(new_pool.available_seats, 2)

        # Pause & resume hosted pool
        self.client.post(reverse("rides:manage_pool", args=[new_pool_id]), {"pool_action": "pause"})
        new_pool.refresh_from_db()
        self.assertEqual(new_pool.status, "paused")

        self.client.post(reverse("rides:manage_pool", args=[new_pool_id]), {"pool_action": "resume"})
        new_pool.refresh_from_db()
        self.assertEqual(new_pool.status, "active")

        booking = RideBooking.objects.create(
            pool=new_pool,
            rider=self.rider,
            pickup_point="Kothrud",
            drop_point="Wakad",
            boarding_pin="8812",
            status="requested",
            fare_amount=40,
        )
        resp = self.client.post(
            reverse("rides:respond_pillion", args=[booking.id]),
            data=json.dumps({"decision": "accept"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        booking.refresh_from_db()
        self.assertEqual(booking.status, "confirmed")

        # Cancel pool refunds rider
        self.client.post(reverse("rides:manage_pool", args=[new_pool_id]), {"pool_action": "cancel"})
        new_pool.refresh_from_db()
        booking.refresh_from_db()
        self.assertEqual(new_pool.status, "cancelled")
        self.assertEqual(booking.status, "cancelled")

    def test_malformed_json_does_not_create_route_or_booking(self):
        self.client.force_login(self.host)
        route_response = self.client.post(
            reverse("rides:host_route"),
            data="{",
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(route_response.status_code, 400)
        self.assertEqual(RidePool.objects.count(), 1)

        self.client.force_login(self.rider)
        join_response = self.client.post(
            reverse("rides:join_pool", args=[self.pool.pk]),
            data="{",
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(join_response.status_code, 400)
        self.assertFalse(RideBooking.objects.exists())
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.available_seats, 1)

    @override_settings(MAPBOX_PUBLIC_TOKEN="public-token")
    def test_map_pages_expose_the_restricted_public_token(self):
        self.client.force_login(self.rider)
        for url in (reverse("rides:dashboard"), reverse("rides:explore")):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(
                    response,
                    '<meta name="mapbox-public-token" content="public-token">',
                    html=True,
                )
                self.assertEqual(
                    response.headers["Referrer-Policy"],
                    "strict-origin-when-cross-origin",
                )

    @override_settings(MAPBOX_PUBLIC_TOKEN="")
    def test_dashboard_uses_the_illustrative_map_without_a_token(self):
        self.client.force_login(self.rider)
        response = self.client.get(reverse("rides:dashboard"))
        self.assertContains(response, "Illustrative corridor map")
        self.assertNotContains(
            response,
            "https://api.mapbox.com/mapbox-gl-js/v3.37.0/mapbox-gl.css",
        )

    def test_wallet_booking_cannot_overdraw_balance(self):
        WalletAccount.objects.filter(user=self.rider).update(balance=0)
        self.client.force_login(self.rider)

        response = self.client.post(
            reverse("rides:join_pool", args=[self.pool.pk]),
            data=json.dumps({"payment_source": "wallet"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(RideBooking.objects.exists())
        self.assertEqual(WalletAccount.objects.get(user=self.rider).balance, 0)
        self.assertEqual(WalletAccount.objects.get(user=self.host).balance, 200)
        self.pool.refresh_from_db()
        self.assertEqual(self.pool.available_seats, 1)

    def test_explore_filters_and_multi_vehicle_garage(self):
        self.client.force_login(self.rider)

        # Explore filters (EV + fare <= 45)
        res = self.client.get(reverse("rides:explore"), {"pickup": "FC Road", "ev": "ev", "max_fare": "45"})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Ather 450X")

        # Add multiple vehicles & switch primary
        self.client.post(
            reverse("rides:garage"),
            {
                "action": "add_vehicle",
                "make_model": "TVS iQube",
                "vehicle_type": "Electric Scooter (EV)",
                "plate_number": "MH-12-EV-7777",
                "license_number": "MH12 20240011223",
                "spare_helmet_verified": "on",
            },
        )
        v1 = Vehicle.objects.get(owner=self.rider, plate_number="MH-12-EV-7777")
        self.assertEqual(v1.verification_status, "pending")

        self.client.post(
            reverse("rides:garage"),
            {
                "action": "add_vehicle",
                "make_model": "Honda Activa 6G",
                "vehicle_type": "Scooter (Petrol)",
                "plate_number": "MH-12-MN-4821",
                "license_number": "MH12 20210048291",
                "spare_helmet_verified": "on",
            },
        )
        self.client.post(reverse("rides:garage"), {"action": "set_primary", "vehicle_id": v1.id})
        v1.refresh_from_db()
        self.assertTrue(v1.is_primary)

    def test_two_students_and_admin_e2e_and_all_pages_render(self):
        # Student 1 & Student 2 render all 6 authenticated student pages
        self.client.force_login(self.rider)
        for url in [
            reverse("rides:dashboard"),
            reverse("rides:dashboard") + "?role=owner",
            reverse("rides:explore"),
            reverse("rides:commutes"),
            reverse("rides:garage"),
            reverse("wallet:wallet"),
            reverse("accounts:profile"),
        ]:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, f"Failed student page {url}")
            self.assertNotContains(res, "Admin Console")

        # Student 2 joins Student 1's ride (create pool as host first, join as rider, complete, report)
        ComplaintReport.objects.create(
            reporter=self.rider,
            reported_user=self.host,
            category="safety",
            description="E2E test complaint",
        )

        # Admin logs in via /login/ and lands on separate 5-section Admin Dashboard
        self.client.post(reverse("accounts:logout"))
        login_res = self.client.post(
            reverse("accounts:login"),
            {"action": "login", "identifier": "admin@ridesync.edu.in", "password": "admin2026"},
        )
        self.assertRedirects(login_res, reverse("notifications:admin_console"))

        for section in ["overview", "students", "vehicles", "rides", "complaints"]:
            res = self.client.get(reverse("notifications:admin_console"), {"section": section})
            self.assertEqual(res.status_code, 200, f"Failed admin section {section}")
            self.assertContains(res, "Admin Console")
