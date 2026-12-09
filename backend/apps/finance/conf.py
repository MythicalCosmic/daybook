"""`get_settings(company)`: the lazy settings row of the finance ledger
(`apps.core.settings_rows.get_or_create_for`)."""

from apps.core.settings_rows import get_or_create_for
from apps.finance.models import FinanceSettings


def new_settings(company) -> dict:
    """What a company's new `FinanceSettings` starts with besides the field defaults: a business
    that sells medicines can't pay the turnover tax (Tax Code art. 461 part 2 item 14), so it
    starts on VAT at 12 %. Saved settings are never changed by this; the owner still confirms the
    regime, and the tax page still warns a medicine seller left on the turnover tax."""
    from apps.finance.taxes import sells_medicines

    if not sells_medicines(company):
        return {}
    regime = FinanceSettings.TaxRegime.VAT
    return {"tax_regime": regime, "vat_percent": FinanceSettings.REGIME_VAT[regime]}


def get_settings(company) -> FinanceSettings:
    """The company's `FinanceSettings`, made on first read with the defaults (`new_settings`)."""
    return get_or_create_for(FinanceSettings, company, defaults=lambda: new_settings(company))
