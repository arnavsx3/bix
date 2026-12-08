"""Monthly cost of the standby region, from an Infracost breakdown.

The game day prices its own Terraform plan with Infracost (milestone 5), so
the cost of warm standby and pilot light comes from committed drill reports
like every other number. Infracost uses AWS list prices and, without a usage
file, leaves out usage-based charges such as data transfer and requests.

Only the modules that exist for the standby region are counted. The `dns`
and `monitoring` modules span both regions and cost cents a month, so they
are left out rather than split.
"""

from decimal import Decimal
from typing import Any

STANDBY_MODULES = (
    "module.network_standby",
    "module.compute_standby",
    "module.database_standby",
    "module.failover",
)


class CostError(ValueError):
    pass


def is_standby(address: str) -> bool:
    return any(
        address == m or address.startswith((f"{m}[", f"{m}.")) for m in STANDBY_MODULES
    )


def standby_cost(breakdown: dict[str, Any]) -> dict[str, Any]:
    """Sums the monthly cost of the standby resources in a breakdown."""
    currency = breakdown.get("currency", "USD")
    if currency != "USD":
        raise CostError(f"expected USD prices, got {currency}")
    total = Decimal(0)
    priced = 0
    for project in breakdown.get("projects", []):
        resources = (project.get("breakdown") or {}).get("resources") or []
        for resource in resources:
            if not is_standby(resource.get("name", "")):
                continue
            monthly = resource.get("monthlyCost")
            if monthly is not None:
                total += Decimal(monthly)
            priced += 1
    if priced == 0:
        raise CostError("no standby resources in the Infracost breakdown")
    return {
        "standby_monthly_usd": float(round(total, 2)),
        "resources": priced,
        "modules": list(STANDBY_MODULES),
        "source": "infracost, AWS list prices, usage-based charges excluded",
    }
