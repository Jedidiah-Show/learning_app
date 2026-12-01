import hashlib
import ipaddress
import os
import re
import socket
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.message import Message
from unittest.mock import MagicMock, patch

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app import create_app, db
from app.encrypted_types import ENCRYPTED_PREFIX
from app.models import (
    GeminiUsageBucket, PasswordResetToken, PracticeWorkspace, User,
)
from app.services.security import safe_fetch
from app.rate_limit import RATE_LIMIT_CONFIG, _bucket_key, _get_config, identity_hash
from app.user_preferences import get_user_preferences


class SecurityHardeningTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.previous_database_url = os.environ.get('DATABASE_URL')
        os.environ['DATABASE_URL'] = f"sqlite:///{self.temp_dir.name}/test.db"
        self.app = create_app()
        self.app.config.update(
            TESTING=True,
            GEMINI_API_KEY=None,
            TOKEN_ENCRYPTION_KEY='test-token-encryption-key',
        )
        with self.app.app_context():
            db.create_all()
        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()
        if self.previous_database_url is None:
            os.environ.pop('DATABASE_URL', None)
        else:
            os.environ['DATABASE_URL'] = self.previous_database_url
        self.temp_dir.cleanup()

    def register(self, client=None, username='learner'):
        client = client or self.client
        response = client.post('/register', data={
            'username': username,
            'email': f'{username}@example.test',
            'phone': '+15551234567' if username == 'learner' else '',
            'password': 'secure-pass-123',
            'confirm_password': 'secure-pass-123',
            'full_name': username.title(),
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        return response

    def login(self, client, username='learner', password='secure-pass-123'):
        return client.post('/login', data={
            'username': username,
            'password': password,
        }, follow_redirects=False)

    def test_security_headers_are_set_on_html_responses(self):
        response = self.client.get('/login')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(response.headers['X-Frame-Options'], 'SAMEORIGIN')
        self.assertNotIn('Content-Security-Policy-Report-Only', response.headers)
        csp = response.headers.get('Content-Security-Policy')
        self.assertIsNotNone(csp)
        self.assertIn("default-src 'self'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertIn('frame-ancestors', csp)
        self.assertIn('nonce-', csp)

    def test_csrf_guard_can_be_enabled_in_tests_and_checks_form_and_header_tokens(self):
        self.app.config['CSRF_ENABLED'] = True
        page = self.client.get('/login')
        token = re.search(
            rb'<meta name="csrf-token" content="([^"]+)"', page.data
        ).group(1).decode()

        payload = {'username': 'missing', 'password': 'wrong'}
        for headers in ({}, {'X-CSRF-Token': 'invalid'}):
            with self.subTest(headers=headers):
                rejected = self.client.post(
                    '/login', data=payload, headers=headers
                )
                self.assertEqual(rejected.status_code, 400)
                self.assertIn(b'CSRF validation failed', rejected.data)

        accepted = self.client.post(
            '/login', data=payload, headers={'X-CSRF-Token': token}
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertNotIn(b'CSRF validation failed', accepted.data)
        self.assertIn(b'Invalid username or password', accepted.data)

        form_accepted = self.client.post(
            '/register',
            data={'csrf_token': token},
        )
        self.assertEqual(form_accepted.status_code, 200)
        self.assertNotIn(b'CSRF validation failed', form_accepted.data)

    def test_account_changes_require_current_password(self):
        self.register()
        missing = self.client.post(
            '/account/update', json={'email': 'changed@example.test'}
        )
        self.assertEqual(missing.status_code, 400)
        wrong = self.client.post('/account/update', json={
            'phone': '+15557654321',
            'current_password': 'not-the-password',
        })
        self.assertEqual(wrong.status_code, 400)
        with self.app.app_context():
            user = User.query.one()
            self.assertEqual(user.email, 'learner@example.test')
            self.assertEqual(user.phone, '+15551234567')

        changed = self.client.post('/account/update', json={
            'phone': '+15557654321',
            'current_password': 'secure-pass-123',
        })
        self.assertEqual(changed.status_code, 200, changed.get_json())

    def test_sensitive_account_change_invalidates_other_sessions(self):
        self.register()
        other = self.app.test_client()
        self.login(other)
        self.assertEqual(other.get('/profile').status_code, 200)

        response = self.client.post('/account/update', json={
            'phone': '+15557654321',
            'current_password': 'secure-pass-123',
        })
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(other.get('/profile').status_code, 302)
        self.assertEqual(self.client.get('/profile').status_code, 200)

    def test_failed_account_update_keeps_the_current_session_valid(self):
        self.register()
        with self.app.app_context(), patch(
            'app.routes.auth.db.session.commit',
            side_effect=IntegrityError(
                'UPDATE user', {}, Exception('duplicate email or phone')
            ),
        ):
            response = self.client.post('/account/update', json={
                'phone': '+15557654321',
                'current_password': 'secure-pass-123',
            })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get('/profile').status_code, 200)

    def test_password_reset_invalidates_existing_sessions(self):
        self.register()
        other = self.app.test_client()
        self.login(other)
        self.assertEqual(other.get('/profile').status_code, 200)

        raw_token = 'known-reset-token-for-tests'
        with self.app.app_context():
            user = User.query.one()
            db.session.add(PasswordResetToken(
                user_id=user.id,
                token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
            ))
            db.session.commit()

        response = self.client.post(
            f'/reset-password/{raw_token}',
            data={
                'password': 'new-secure-pass-456',
                'confirm_password': 'new-secure-pass-456',
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(other.get('/profile').status_code, 302)
        old_login = self.app.test_client().post('/login', data={
            'username': 'learner',
            'password': 'secure-pass-123',
        })
        self.assertEqual(old_login.status_code, 200)
        new_login = self.app.test_client().post('/login', data={
            'username': 'learner',
            'password': 'new-secure-pass-456',
        })
        self.assertEqual(new_login.status_code, 302)

    def test_login_rate_limit_returns_retry_after(self):
        self.app.config['RATE_LIMIT_ENABLED'] = True
        response = None
        for _ in range(9):
            response = self.client.post('/login', data={
                'username': 'missing-user',
                'password': 'wrong-password',
            })
        self.assertEqual(response.status_code, 429)
        self.assertGreaterEqual(int(response.headers['Retry-After']), 1)
        self.assertEqual(response.headers['X-RateLimit-Limit'], '8')
        self.assertEqual(response.headers['X-RateLimit-Window'], '300')

    def test_rate_limit_policies_and_bucket_identities_are_centralized(self):
        self.assertEqual(_get_config('api-strict'), RATE_LIMIT_CONFIG['api-strict'])
        self.assertEqual(_get_config('unknown-policy'), RATE_LIMIT_CONFIG['api-general'])
        self.assertEqual(
            _bucket_key('login-account', 'private@example.test'),
            f'login-account:{identity_hash("private@example.test")}',
        )

    def test_admin_ai_json_uses_configured_rate_limit_buckets(self):
        with (
            patch.dict(os.environ, {'LESSON_EXTRAS_TOKEN': 'test-admin-token'}),
            patch('app.routes.admin.enforce_rate_limit') as enforce,
            patch('app.gemini.generate_json', return_value={'ok': True}),
        ):
            response = self.client.post(
                '/api/admin/ai/json',
                headers={'X-Admin-Token': 'test-admin-token'},
                json={'prompt': 'test'},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [call.args[0] for call in enforce.call_args_list],
            ['admin-ai-json-burst', 'admin-ai-json-daily'],
        )

    def test_oauth_tokens_are_encrypted_at_rest(self):
        self.register()
        with self.app.app_context():
            user = User.query.one()
            user.google_access_token = 'plain-access-token'
            user.google_refresh_token = 'plain-refresh-token'
            db.session.commit()
            raw_access = db.session.execute(
                text('SELECT google_access_token FROM user')
            ).scalar_one()
            raw_refresh = db.session.execute(
                text('SELECT google_refresh_token FROM user')
            ).scalar_one()
            self.assertTrue(raw_access.startswith(ENCRYPTED_PREFIX))
            self.assertTrue(raw_refresh.startswith(ENCRYPTED_PREFIX))
            self.assertNotIn('plain-access-token', raw_access)
            db.session.expire_all()
            refreshed = User.query.one()
            self.assertEqual(refreshed.google_access_token, 'plain-access-token')
            self.assertEqual(refreshed.google_refresh_token, 'plain-refresh-token')

    def test_disconnect_revokes_google_authorization(self):
        self.register()
        with self.app.app_context():
            user = User.query.one()
            user.google_access_token = 'access-token'
            user.google_refresh_token = 'refresh-token'
            db.session.commit()

        class FakeResponse:
            status_code = 200

        with patch('requests.post', return_value=FakeResponse()) as post:
            response = self.client.post('/api/calendar/disconnect')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()['google_revoked'])
        post.assert_called_once()
        self.assertEqual(post.call_args.kwargs['data']['token'], 'refresh-token')
        with self.app.app_context():
            user = User.query.one()
            self.assertIsNone(user.google_access_token)
            self.assertIsNone(user.google_refresh_token)

    def test_force_local_delete_proceeds_when_calendar_cleanup_fails(self):
        self.register()
        with patch(
            'app.routes.auth._run_calendar_cleanup',
            return_value=(False, RuntimeError('calendar unavailable')),
        ), patch(
            'app.google_calendar.revoke_authorization', return_value=False
        ):
            blocked = self.client.post('/account/delete', json={
                'current_password': 'secure-pass-123',
            })
            self.assertEqual(blocked.status_code, 502)
            self.assertTrue(blocked.get_json()['force_local_required'])
            with self.app.app_context():
                self.assertEqual(User.query.count(), 1)

            forced = self.client.post('/account/delete', json={
                'current_password': 'secure-pass-123',
                'force_local': True,
            })
        self.assertEqual(forced.status_code, 200, forced.get_json())
        self.assertTrue(forced.get_json()['force_local'])
        with self.app.app_context():
            self.assertEqual(User.query.count(), 0)

    def test_reset_preserves_ai_usage_and_clears_practice_workspace(self):
        self.register()
        with self.app.app_context():
            user = User.query.one()
            db.session.add(GeminiUsageBucket(
                user_id=user.id,
                window='day',
                bucket_start=datetime.now(timezone.utc).replace(
                    hour=0, minute=0, second=0, microsecond=0
                ),
                request_count=7,
            ))
            db.session.add(PracticeWorkspace(
                user_id=user.id, exercise_id='exercise-1', source='print(1)',
            ))
            db.session.commit()

        with patch(
            'app.routes.auth._run_calendar_cleanup', return_value=(True, None)
        ), patch(
            'app.google_calendar.revoke_authorization', return_value=True
        ):
            response = self.client.post('/account/reset', json={
                'current_password': 'secure-pass-123',
            })
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.client.get('/profile').status_code, 200)
        with self.app.app_context():
            self.assertEqual(GeminiUsageBucket.query.count(), 1)
            self.assertEqual(PracticeWorkspace.query.count(), 0)


class ProductionCookieTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {
            'APP_ENV': 'production',
            'SECRET_KEY': 'production-test-secret-key',
            'TOKEN_ENCRYPTION_KEY': 'production-test-token-key',
            'DATABASE_URL': f'sqlite:///{self.temp_dir.name}/test.db',
        }, clear=False)
        self.environment.start()
        self.app = create_app()
        self.app.config.update(TESTING=True, GEMINI_API_KEY=None)
        with self.app.app_context():
            db.create_all()
        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()
        self.environment.stop()
        self.temp_dir.cleanup()

    def test_session_cookie_is_secure_httponly_and_lax(self):
        response = self.client.post('/register', data={
            'username': 'cookielearner',
            'email': 'cookielearner@example.test',
            'password': 'secure-pass-123',
            'confirm_password': 'secure-pass-123',
            'full_name': 'Cookie Learner',
        })
        cookies = response.headers.getlist('Set-Cookie')
        session_cookie = next(
            cookie for cookie in cookies if cookie.startswith('session=')
        )
        self.assertIn('Secure', session_cookie)
        self.assertIn('HttpOnly', session_cookie)
        self.assertIn('SameSite=Lax', session_cookie)


class CsrfCoverageTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({'TESTING': True})
        self.app.config.update(CSRF_ENABLED=True)
        self.client = self.app.test_client()
        with self.app.app_context():
            db.drop_all()
            db.create_all()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self):
        page = self.client.get('/register')
        token = re.search(
            rb'<meta name="csrf-token" content="([^"]+)"', page.data
        ).group(1).decode()
        self.client.post('/register', data={
            'username': 'csrfuser',
            'email': 'csrf@example.test',
            'password': 'secure-pass-123',
            'confirm_password': 'secure-pass-123',
            'full_name': 'CSRF User',
        }, headers={'X-CSRF-Token': token}, follow_redirects=True)
        # Trigger context processor
        self.client.get('/')
        with self.client.session_transaction() as sess:
            token = sess.get('_csrf_token')
        self.assertTrue(token)
        return token

    def test_mutating_endpoints_reject_missing_csrf(self):
        self._login()
        # These endpoints should reject without CSRF
        for method, path, payload in [
            ('post', '/api/calendar/schedule', {'lesson_id': '0.01'}),
            ('post', '/api/integrations/probe', {}),
            ('post', '/api/calendar/sync-all', {}),
            ('post', '/api/settings/preferences', {'track_streaks': True}),
        ]:
            for headers in ({}, {'X-CSRF-Token': 'invalid'}):
                with self.subTest(path=path, headers=headers):
                    if method == 'post':
                        resp = self.client.post(path, json=payload, headers=headers)
                    else:
                        resp = self.client.get(path, headers=headers)
                    self.assertEqual(resp.status_code, 400)

    def test_mutating_endpoints_accept_valid_csrf(self):
        token = self._login()
        for path, payload in [
            ('/api/calendar/schedule', {'day_number': 1}),
            ('/api/integrations/probe', {'targets': []}),
            ('/api/calendar/sync-all', {}),
            ('/api/settings/preferences', {'progress': {'track_streaks': True}}),
        ]:
            with self.subTest(path=path):
                response = self.client.post(
                    path, json=payload, headers={'X-CSRF-Token': token}
                )
                self.assertNotEqual(response.status_code, 400)

        with self.app.app_context():
            user = User.query.filter_by(username='csrfuser').one()
            self.assertTrue(get_user_preferences(user)['progress']['track_streaks'])
            # Calendar schedule/sync endpoints may legitimately return 401/403/409
            # depending on plan/OAuth state; the CSRF acceptance is asserted above
            # (status != 400). Avoid brittle side-effect coupling here.


class SafeFetchTests(unittest.TestCase):
    def test_fetch_pins_public_address_and_preserves_safe_headers_and_path(self):
        response = MagicMock()
        response.status = 200
        response.headers = Message()
        response.read.return_value = b'{"ok":true}'
        address = ipaddress.ip_address('93.184.216.34')
        with patch(
            'app.services.security._resolve_public_addresses',
            return_value=[address],
        ), patch(
            'app.services.security._PinnedHTTPSConnection',
        ) as connection_factory:
            connection = connection_factory.return_value
            connection.getresponse.return_value = response
            body = safe_fetch(
                'https://api.github.com/repos/learner/project?per_page=1',
                headers={'Authorization': 'Bearer test-token'},
            )

        self.assertEqual(body, '{"ok":true}')
        connection_factory.assert_called_once_with(
            'api.github.com', '93.184.216.34', 443, 10.0,
        )
        request = connection.request.call_args
        self.assertEqual(request.args, ('GET', '/repos/learner/project?per_page=1'))
        self.assertEqual(
            request.kwargs['headers']['Authorization'], 'Bearer test-token',
        )
        self.assertEqual(request.kwargs['headers']['Host'], 'api.github.com')

    def test_fetch_rejects_private_dns_and_redirects(self):
        with patch(
            'app.services.security.socket.getaddrinfo',
            return_value=[(
                socket.AF_INET, socket.SOCK_STREAM, 6, '',
                ('127.0.0.1', 443),
            )],
        ):
            with self.assertRaisesRegex(ValueError, 'non-public'):
                safe_fetch('https://api.github.com/repos/learner/project')

        response = MagicMock()
        response.status = 302
        with patch(
            'app.services.security._resolve_public_addresses',
            return_value=[ipaddress.ip_address('93.184.216.34')],
        ), patch(
            'app.services.security._PinnedHTTPSConnection',
        ) as connection_factory:
            connection_factory.return_value.getresponse.return_value = response
            with self.assertRaisesRegex(RuntimeError, 'Redirects are not allowed'):
                safe_fetch('https://api.github.com/repos/learner/project')

    def test_fetch_rejects_headers_that_can_override_connection_routing(self):
        with self.assertRaisesRegex(ValueError, 'restricted request header'):
            safe_fetch(
                'https://api.github.com/repos/learner/project',
                headers={'Host': '127.0.0.1'},
            )


if __name__ == '__main__':
    unittest.main()
