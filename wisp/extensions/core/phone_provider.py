"""Hermes authentication provider for locally approved Wisp Android devices."""
from hermes_cli.dashboard_auth import (DashboardAuthProvider, InvalidCredentialsError,
                                       RefreshExpiredError, Session)
from .phone_devices import Denied, Devices


class PhoneProvider(DashboardAuthProvider):
    name = 'wisp-phone'
    display_name = 'Wisp 手機'
    supports_password = True
    interactive_login = False

    def __init__(self, path):
        self.devices = Devices(path)

    def _session(self, token, expires):
        return Session(user_id='morris', email='', display_name='morris', org_id='', provider=self.name,
                       expires_at=expires, access_token=token, refresh_token='')

    def complete_password_login(self, *, username, password):
        if username != 'morris':
            raise InvalidCredentialsError()
        try:
            token, expires = self.devices.login(password)
        except Denied:
            raise InvalidCredentialsError() from None
        return self._session(token, expires)

    def verify_session(self, *, access_token):
        if not access_token or not access_token.startswith('wisp-phone-v1.'):
            return None
        row = self.devices.verify('workspace', access_token)
        return self._session(access_token, row['expires']) if row else None

    def refresh_session(self, *, refresh_token):
        raise RefreshExpiredError()

    def revoke_session(self, *, refresh_token):
        pass

    def start_login(self, *, redirect_uri):
        raise NotImplementedError()

    def complete_login(self, *, code, state, code_verifier, redirect_uri):
        raise NotImplementedError()
