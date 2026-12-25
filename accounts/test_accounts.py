import json
import re
from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.core.mail.backends.locmem import EmailBackend as LocmemEmailBackend
from django.contrib.auth.hashers import check_password, make_password
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import OTPVerification, StudentUser
from notifications.email_delivery import encrypt_app_password
from notifications.models import GmailSMTPConfiguration
from wallet.models import WalletAccount


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class GmailEmailOTPTests(TestCase):
    @patch("notifications.email_delivery.get_connection")
    def test_email_otp_uses_saved_gmail_sender(self, mock_get_connection):
        GmailSMTPConfiguration.objects.create(
            pk=1,
            sender_email="ridesync.sender@gmail.com",
            encrypted_app_password=encrypt_app_password("abcd efgh ijkl mnop"),
            is_enabled=True,
        )
        mock_get_connection.return_value = LocmemEmailBackend()

        response = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps(
                {
                    "channel": "college_email",
                    "target": "student@imcc.edu.in",
                    "purpose": "register",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["delivery"], "smtp")
        self.assertNotIn("dev_otp", response.json())
        self.assertEqual(mail.outbox[0].from_email, "ridesync.sender@gmail.com")
        self.assertEqual(mail.outbox[0].to, ["student@imcc.edu.in"])
        mock_get_connection.assert_called_once_with(
            backend="django.core.mail.backends.smtp.EmailBackend",
            host="smtp.gmail.com",
            port=587,
            username="ridesync.sender@gmail.com",
            password="abcd efgh ijkl mnop",
            use_tls=True,
            timeout=10,
            fail_silently=False,
        )


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class PasswordResetTests(TestCase):
    def setUp(self):
        self.user = StudentUser.objects.create_user(
            username="reset_student",
            email="reset.student@imcc.edu.in",
            password="OriginalPassword!2026",
            phone="+91 98450 21890",
            college_email_verified=True,
            mobile_verified=True,
        )

    @patch("accounts.views.send_whatsapp_otp", return_value=(True, "whatsapp", None))
    def test_password_reset_requires_both_codes_and_updates_password(self, mock_send):
        send_response = self.client.post(
            reverse("accounts:password_reset_send_otp"),
            data=json.dumps({"identifier": self.user.email}),
            content_type="application/json",
        )

        self.assertEqual(send_response.status_code, 200)
        self.assertTrue(send_response.json()["ok"])
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])

        email_otp = OTPVerification.objects.get(
            channel="college_email", target=self.user.email
        )
        mobile_otp = OTPVerification.objects.get(
            channel="mobile", target=self.user.phone
        )
        mobile_code = mock_send.call_args.args[1]
        email_code = re.search(r"\b[0-9]{6}\b", mail.outbox[0].body).group()
        mock_send.assert_called_once_with(
            self.user.phone, mobile_code, purpose="password_reset"
        )

        reset_url = reverse("accounts:password_reset_confirm")
        payload = {
            "identifier": self.user.email,
            "email_code": email_code,
            "mobile_code": "000000" if mobile_code != "000000" else "000001",
            "password": "NewRiverstone!2032",
            "password_confirm": "NewRiverstone!2032",
        }
        rejected = self.client.post(
            reset_url, data=json.dumps(payload), content_type="application/json"
        )
        self.assertEqual(rejected.status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("OriginalPassword!2026"))

        payload["mobile_code"] = mobile_code
        reset = self.client.post(
            reset_url, data=json.dumps(payload), content_type="application/json"
        )
        self.assertEqual(reset.status_code, 200)
        self.assertTrue(reset.json()["ok"])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NewRiverstone!2032"))
        self.assertFalse(OTPVerification.objects.filter(pk__in=[email_otp.pk, mobile_otp.pk]).exists())

    @patch(
        "accounts.views.send_whatsapp_otp",
        return_value=(False, "offline", "WhatsApp gateway is offline."),
    )
    def test_password_reset_cleans_up_codes_when_whatsapp_delivery_fails(self, _mock_send):
        response = self.client.post(
            reverse("accounts:password_reset_send_otp"),
            data=json.dumps({"identifier": self.user.email}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.json()["ok"])
        self.assertFalse(OTPVerification.objects.exists())
        self.assertFalse(mail.outbox)

    def test_password_reset_request_is_generic_for_unknown_accounts(self):
        response = self.client.post(
            reverse("accounts:password_reset_send_otp"),
            data=json.dumps({"identifier": "unknown@imcc.edu.in"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertFalse(OTPVerification.objects.exists())


class OTPAbuseControlTests(TestCase):
    def test_challenge_expires_after_five_incorrect_codes(self):
        otp = OTPVerification.objects.create(
            channel="college_email",
            purpose="register",
            target="otp-limit@imcc.edu.in",
            code=make_password("123456"),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        url = reverse("accounts:verify_otp")

        for _ in range(5):
            response = self.client.post(
                url,
                data=json.dumps(
                    {
                        "channel": "college_email",
                        "target": otp.target,
                        "code": "000000",
                    }
                ),
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 400)

        otp.refresh_from_db()
        self.assertEqual(otp.failed_attempts, 5)
        self.assertTrue(otp.is_expired())

    @patch("accounts.views.send_email", return_value=(1, "smtp"))
    def test_otp_send_is_rate_limited_per_target(self, _mock_send):
        payload = json.dumps(
            {
                "channel": "college_email",
                "target": "rate-limit@imcc.edu.in",
                "purpose": "register",
            }
        )
        responses = [
            self.client.post(
                reverse("accounts:send_otp"),
                data=payload,
                content_type="application/json",
            )
            for _ in range(6)
        ]

        self.assertTrue(all(response.status_code == 200 for response in responses[:5]))
        self.assertEqual(responses[5].status_code, 429)
        self.assertEqual(OTPVerification.objects.count(), 5)
        codes = [
            re.search(r"\b[0-9]{6}\b", call.args[1]).group()
            for call in _mock_send.call_args_list
        ]
        stored_otps = OTPVerification.objects.order_by("pk")
        for otp, code in zip(stored_otps, codes):
            self.assertTrue(check_password(code, otp.code))

    def test_csrf_is_required_for_public_auth_mutations(self):
        response = Client(enforce_csrf_checks=True).post(
            reverse("accounts:verify_otp"),
            data=json.dumps(
                {
                    "channel": "college_email",
                    "target": "csrf@imcc.edu.in",
                    "code": "123456",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)


class MobileNavigationTests(TestCase):
    def test_mobile_navigation_has_four_tabs_and_profile_shortcuts(self):
        user = StudentUser.objects.create_user(
            username="mobile_nav_student",
            email="mobile.nav@imcc.edu.in",
            password="pass12345",
        )
        self.client.force_login(user)
        response = self.client.get(reverse("accounts:profile"))

        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        mobile_nav = re.search(
            r'<nav aria-label="Mobile"[^>]*>(.*?)</nav>',
            page,
            re.DOTALL,
        )
        self.assertIsNotNone(mobile_nav)
        mobile_nav_html = mobile_nav.group(1)
        self.assertEqual(len(re.findall(r"<a\b", mobile_nav_html)), 4)
        for label in ("Home", "Explore", "Trips", "Profile"):
            self.assertIn(label, mobile_nav_html)
        self.assertNotIn(reverse("rides:garage"), mobile_nav_html)
        self.assertNotIn(reverse("wallet:wallet"), mobile_nav_html)
        self.assertIn(f'href="{reverse("rides:garage")}"', page)
        self.assertIn(f'href="{reverse("wallet:wallet")}"', page)
        self.assertIn(f'action="{reverse("accounts:logout")}"', page)
        self.assertIn('id="profile-logout-form"', page)

    def test_malformed_auth_json_returns_bad_request(self):
        response = self.client.post(
            reverse("accounts:password_reset_send_otp"),
            data="{",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["ok"])


@override_settings(
    BAILEYS_GATEWAY_ENABLED=False,
    DEBUG=True,
    EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend",
)
class AccountsFlowTests(TestCase):
    def test_password_login_rejects_external_next_url(self):
        user = StudentUser.objects.create_user(
            username="redirect_user",
            email="redirect@imcc.edu.in",
            password="SecureRiver!2040",
        )

        response = self.client.post(
            reverse("accounts:login"),
            {
                "action": "login",
                "identifier": user.email,
                "password": "SecureRiver!2040",
                "next": "https://attacker.example",
            },
        )

        self.assertRedirects(response, reverse("rides:dashboard"))

    def test_otp_registration_and_login_flow(self):
        # Send email OTP
        res_email = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({"channel": "college_email", "target": "new.student@imcc.edu.in"}),
            content_type="application/json",
        )
        self.assertEqual(res_email.status_code, 200)
        email_code = res_email.json()["dev_otp"]
        self.assertTrue(
            OTPVerification.objects.filter(
                channel="college_email",
                target="new.student@imcc.edu.in",
                purpose="register",
            ).exists()
        )

        # Send mobile OTP
        res_mob = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({"channel": "mobile", "target": "+91 98000 11223"}),
            content_type="application/json",
        )
        self.assertEqual(res_mob.status_code, 200)
        mobile_code = res_mob.json()["dev_otp"]
        self.assertTrue(
            OTPVerification.objects.filter(
                channel="mobile",
                target="+91 98000 11223",
                purpose="register",
            ).exists()
        )

        # Registration should fail before OTP verification
        res_fail = self.client.post(
            reverse("accounts:login"),
            {
                "action": "register",
                "first_name": "Kiran",
                "last_name": "Patil",
                "gender": "male",
                "campus": "IMCC, Pune",
                "college_email": "new.student@imcc.edu.in",
                "mobile": "+91 98000 11223",
                "password": "securepassword123",
            },
        )
        self.assertEqual(res_fail.status_code, 200)
        self.assertFalse(StudentUser.objects.filter(email="new.student@imcc.edu.in").exists())

        # Verify both OTPs
        self.assertEqual(
            self.client.post(
                reverse("accounts:verify_otp"),
                data=json.dumps(
                    {
                        "channel": "college_email",
                        "target": "new.student@imcc.edu.in",
                        "code": email_code,
                    }
                ),
                content_type="application/json",
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                reverse("accounts:verify_otp"),
                data=json.dumps(
                    {
                        "channel": "mobile",
                        "target": "+91 98000 11223",
                        "code": mobile_code,
                    }
                ),
                content_type="application/json",
            ).status_code,
            200,
        )

        # Register succeeds
        res_ok = self.client.post(
            reverse("accounts:login"),
            {
                "action": "register",
                "first_name": "Kiran",
                "last_name": "Patil",
                "gender": "male",
                "campus": "IMCC, Pune",
                "college_email": "new.student@imcc.edu.in",
                "mobile": "+91 98000 11223",
                "password": "securepassword123",
            },
        )
        self.assertRedirects(res_ok, reverse("rides:dashboard"))
        user = StudentUser.objects.get(email="new.student@imcc.edu.in")
        self.assertTrue(user.college_email_verified)
        self.assertTrue(user.mobile_verified)
        self.assertEqual(user.verification_status, "verified")
        self.assertTrue(WalletAccount.objects.filter(user=user).exists())

        # Logout and login by phone with Ride Host role tab
        self.client.post(reverse("accounts:logout"))
        res_phone_login = self.client.post(
            reverse("accounts:login"),
            {
                "action": "login",
                "identifier": "+91 98000 11223",
                "password": "securepassword123",
                "login_role": "owner",
            },
        )
        self.assertRedirects(res_phone_login, "/dashboard/?role=owner")

        # Logout and verify OTP login works end-to-end
        self.client.post(reverse("accounts:logout"))
        login_otp_response = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({
                "channel": "college_email",
                "target": "new.student@imcc.edu.in",
                "purpose": "login",
            }),
            content_type="application/json",
        )
        self.assertTrue(
            OTPVerification.objects.filter(
                channel="college_email",
                purpose="login",
                target="new.student@imcc.edu.in",
            ).exists()
        )
        res_otp_login = self.client.post(
            reverse("accounts:login"),
            {
                "action": "otp_login",
                "identifier": "new.student@imcc.edu.in",
                "login_otp": login_otp_response.json()["dev_otp"],
                "login_role": "rider",
            },
        )
        self.assertRedirects(res_otp_login, reverse("rides:dashboard"))

    def test_profile_update(self):
        user = StudentUser.objects.create_user(
            username="tester",
            email="tester@imcc.edu.in",
            password="pass12345",
            first_name="Test",
            last_name="User",
        )
        self.client.force_login(user)
        invalid = self.client.post(
            reverse("accounts:profile"),
            {
                "gender": "admin",
                "preferred_role": "superuser",
                "campus": "COEP Pune",
            },
        )
        self.assertRedirects(invalid, reverse("accounts:profile"))
        user.refresh_from_db()
        self.assertEqual(user.gender, "prefer_not")
        self.assertEqual(user.preferred_role, "rider")

        res = self.client.post(
            reverse("accounts:profile"),
            {
                "first_name": "Tanvi",
                "last_name": "Kulkarni",
                "campus": "COEP Pune",
                "student_id_number": "COEP-99",
                "gender": "female",
                "preferred_role": "owner",
                "sos_contact_name": "Campus Guard",
                "sos_contact_phone": "+91 20 1111 2222",
            },
        )
        self.assertRedirects(res, reverse("accounts:profile"))
        user.refresh_from_db()
        self.assertEqual(user.first_name, "Tanvi")
        self.assertEqual(user.preferred_role, "owner")

    def test_inline_otp_registration_prn_role_and_duplicate_checks(self):
        res_get = self.client.get(reverse("accounts:login") + "?mode=register")
        self.assertEqual(res_get.status_code, 200)
        self.assertContains(res_get, "Student registration")

        # Issue OTPs for email and formatted mobile number
        email_send_response = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({
                    "channel": "college_email",
                    "target": "Sneha.Patel@imcc.edu.in",
                    "purpose": "register",
            }),
            content_type="application/json",
        )
        self.assertEqual(email_send_response.status_code, 200)
        mobile_send_response = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({
                    "channel": "mobile",
                    "target": "+91 98220 55441",
                    "purpose": "register",
            }),
            content_type="application/json",
        )
        self.assertEqual(mobile_send_response.status_code, 200)

        # Submit registration directly with inline OTP codes & normalized phone format
        res = self.client.post(
            reverse("accounts:login"),
            {
                "action": "register",
                "first_name": "Sneha",
                "last_name": "Patel",
                "gender": "female",
                "campus": "IMCC, Pune",
                "student_id_number": "IMCC-MCA-2026-099",
                "preferred_role": "owner",
                "college_email": "Sneha.Patel@imcc.edu.in",
                "mobile": "9822055441",
                "email_otp": email_send_response.json()["dev_otp"],
                "mobile_otp": mobile_send_response.json()["dev_otp"],
                "password": "hostpassword99",
            },
        )
        self.assertRedirects(res, "/dashboard/?role=owner")
        created = StudentUser.objects.get(email="sneha.patel@imcc.edu.in")
        self.assertEqual(created.student_id_number, "IMCC-MCA-2026-099")
        self.assertEqual(created.preferred_role, "owner")
        self.assertTrue(WalletAccount.objects.filter(user=created, balance=200).exists())

        # Sending registration OTP for existing email or normalized phone should reject
        self.client.post(reverse("accounts:logout"))
        dup_email_otp = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({
                "channel": "college_email",
                "target": "sneha.patel@imcc.edu.in",
                "purpose": "register",
            }),
            content_type="application/json",
        )
        self.assertEqual(dup_email_otp.status_code, 400)

        dup_phone_otp = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({
                "channel": "mobile",
                "target": "+91 98220-55441",
                "purpose": "register",
            }),
            content_type="application/json",
        )
        self.assertEqual(dup_phone_otp.status_code, 400)


@override_settings(BAILEYS_GATEWAY_ENABLED=True)
class BaileysWhatsAppOTPTests(TestCase):
    def setUp(self):
        self.student = StudentUser.objects.create_user(
            username="aarav_wa",
            email="aarav.wa@imcc.edu.in",
            password="ridepool2026",
            first_name="Aarav",
            last_name="Mehta",
            phone="+91 98450 21890",
        )
        self.staff = StudentUser.objects.create_user(
            username="admin_wa",
            email="admin.wa@ridesync.edu.in",
            password="admin2026",
            first_name="Campus",
            last_name="Admin",
            is_staff=True,
        )

    @override_settings(DEBUG=False)
    @patch("accounts.views.send_whatsapp_otp", return_value=(True, "whatsapp", None))
    def test_send_otp_uses_baileys_whatsapp_when_delivered(self, mock_send):
        res = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({"channel": "mobile", "target": "+91 98450 21890", "purpose": "login"}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["ok"])
        self.assertEqual(
            body["message"],
            "If an eligible account exists, a verification code will be sent.",
        )
        self.assertNotIn("delivery", body)
        self.assertNotIn("dev_otp", body)
        otp = OTPVerification.objects.get(channel="mobile", target="+91 98450 21890")
        otp_code = mock_send.call_args.args[1]
        mock_send.assert_called_once_with("+91 98450 21890", otp_code, purpose="login")
        self.assertTrue(check_password(otp_code, otp.code))

    @patch(
        "accounts.views.send_whatsapp_otp",
        return_value=(False, "not_on_whatsapp", "This mobile number is not registered on WhatsApp."),
    )
    def test_send_otp_rejects_non_whatsapp_number(self, _mock_send):
        res = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({"channel": "mobile", "target": "+91 98000 99887", "purpose": "register"}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 400)
        self.assertFalse(res.json()["ok"])
        self.assertFalse(
            OTPVerification.objects.filter(channel="mobile", target="+91 98000 99887").exists()
        )

    @override_settings(DEBUG=True)
    @patch(
        "accounts.views.send_whatsapp_otp",
        return_value=(False, "not_connected", "WhatsApp Baileys session is not linked yet."),
    )
    def test_send_otp_falls_back_gracefully_when_gateway_not_linked(self, _mock_send):
        res = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({"channel": "mobile", "target": "+91 98450 21890", "purpose": "login"}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["delivery"], "fallback")
        self.assertEqual(body["gateway_status"], "not_connected")
        self.assertIn("dev_otp", body)

    def test_send_otp_login_does_not_disclose_unknown_account(self):
        res = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({"channel": "mobile", "target": "+91 99999 00000", "purpose": "login"}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["ok"])
        self.assertFalse(OTPVerification.objects.exists())

    @patch("accounts.views.send_whatsapp_otp", return_value=(True, "whatsapp", None))
    def test_whatsapp_otp_mobile_login_end_to_end(self, mock_send):
        send_res = self.client.post(
            reverse("accounts:send_otp"),
            data=json.dumps({"channel": "mobile", "target": "+91 98450 21890", "purpose": "login"}),
            content_type="application/json",
        )
        self.assertEqual(send_res.status_code, 200)
        otp = OTPVerification.objects.get(channel="mobile", target="+91 98450 21890")
        otp_code = mock_send.call_args.args[1]

        login_res = self.client.post(
            reverse("accounts:login"),
            {
                "action": "otp_login",
                "identifier": "9845021890",
                "login_otp": otp_code,
                "login_role": "rider",
            },
        )
        self.assertRedirects(login_res, reverse("rides:dashboard"))
        self.assertFalse(OTPVerification.objects.filter(pk=otp.pk).exists())

    @override_settings(DEBUG=True)
    @patch(
        "accounts.views.get_gateway_status",
        return_value={
            "reachable": True,
            "status": "qr_ready",
            "qr_data_url": "data:image/png;base64,FAKEQR",
            "connected_phone": None,
            "connected_name": None,
            "last_error": None,
        },
    )
    @patch(
        "accounts.views.trigger_gateway_action",
        return_value=(True, "Reconnecting Baileys gateway..."),
    )
    def test_whatsapp_gateway_permissions_and_status_api(self, mock_action, _mock_status):
        # Login screen never leaks QR links to students or unauthenticated visitors
        login_res = self.client.get(reverse("accounts:login"))
        self.assertEqual(login_res.status_code, 200)
        self.assertNotContains(login_res, "whatsapp-gateway")
        self.assertNotContains(login_res, "Link QR")

        # Even with DEBUG=True, anonymous visitors cannot view QR or control gateway
        anon_page = self.client.get(reverse("accounts:whatsapp_gateway"))
        self.assertRedirects(
            anon_page, f"{reverse('accounts:login')}?next={reverse('accounts:whatsapp_gateway')}"
        )
        anon_status = self.client.get(reverse("accounts:whatsapp_status")).json()
        self.assertEqual(anon_status["status"], "qr_ready")
        self.assertNotIn("qr_data_url", anon_status)
        self.assertEqual(self.client.post(reverse("accounts:whatsapp_reconnect")).status_code, 403)

        # Regular student cannot access gateway page or controls even with DEBUG=True
        self.client.force_login(self.student)
        denied_page = self.client.get(reverse("accounts:whatsapp_gateway"))
        self.assertRedirects(denied_page, reverse("rides:dashboard"))
        student_status = self.client.get(reverse("accounts:whatsapp_status")).json()
        self.assertNotIn("qr_data_url", student_status)
        self.assertEqual(self.client.post(reverse("accounts:whatsapp_logout")).status_code, 403)

        # Staff admin accesses QR inside Admin Console, sees qr_data_url, and can reconnect
        self.client.force_login(self.staff)
        admin_alias = self.client.get(reverse("notifications:admin_console") + "?section=whatsapp")
        self.assertRedirects(admin_alias, reverse("accounts:whatsapp_gateway"))
        admin_page = self.client.get(reverse("accounts:whatsapp_gateway"))
        self.assertEqual(admin_page.status_code, 200)
        self.assertContains(admin_page, "data:image/png;base64,FAKEQR")
        self.assertContains(admin_page, "Admin Console")
        self.assertContains(admin_page, "WhatsApp OTP (QR)")

        staff_status = self.client.get(reverse("accounts:whatsapp_status")).json()
        self.assertEqual(staff_status["qr_data_url"], "data:image/png;base64,FAKEQR")

        recon = self.client.post(reverse("accounts:whatsapp_reconnect"))
        self.assertEqual(recon.status_code, 200)
        mock_action.assert_called_once_with("reconnect")
