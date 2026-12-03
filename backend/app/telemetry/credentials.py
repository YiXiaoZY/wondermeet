import re
import secrets
from typing import Mapping

from ..brands import BRAND_MAP, adapter_supported, canonical_brand
from ..database import Database


def token_variable(brand, model):
    """Derive the model override, e.g. WONDERMEET_AGIBOT_A3_BRIDGE_TOKEN."""
    suffix = re.sub(r'[^A-Za-z0-9]+', '_', f'{brand}_{model}').strip('_').upper()
    return f'WONDERMEET_{suffix}_BRIDGE_TOKEN'


class BridgeCredentials:
    def __init__(self, database: Database, env: Mapping[str, str]):
        self.database = database
        self.env = env

    def initialize(self):
        with self.database.connect(write_lock=True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            if not db.execute("SELECT 1 FROM settings WHERE key='bridge_token'").fetchone():
                db.execute('INSERT INTO settings VALUES (?,?)', ('bridge_token', secrets.token_urlsafe(32)))

    def default_token(self):
        configured = self.env.get('WONDERMEET_BRIDGE_TOKEN')
        if configured:
            return configured
        with self.database.connect() as db:
            return db.execute("SELECT value FROM settings WHERE key='bridge_token'").fetchone()['value']

    def token_for(self, brand, model):
        brand = canonical_brand(brand)
        if adapter_supported(brand, model):
            configured = self.env.get(token_variable(brand, model), '').strip()
            adapter = BRAND_MAP[brand]
            if not configured and adapter.token_variable:
                configured = self.env.get(adapter.token_variable)
            if configured:
                return configured
        return self.default_token()

    def tokens_for(self, brand, model):
        tokens = [self.token_for(brand, model)]
        if adapter_supported(brand, model):
            for variable in BRAND_MAP[canonical_brand(brand)].legacy_token_variables:
                value = self.env.get(variable, '').strip()
                if value and value not in tokens:
                    tokens.append(value)
        return tokens
