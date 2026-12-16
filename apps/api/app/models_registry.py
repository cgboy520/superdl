"""Aggregate every SQLAlchemy model (alembic autogenerate and test create_all).
The models.py of a new module must be imported here."""

from app.core import audit, outbox, platform_config, ratelimit, workerstate
from app.core.ceph import status as ceph_status
from app.core.db import Base
from app.modules.account import models as account_models
from app.modules.adminapi import models as adminapi_models
from app.modules.billing import models as billing_models
from app.modules.catalog import models as catalog_models
from app.modules.customimages import models as customimages_models
from app.modules.fabric import models as fabric_models
from app.modules.health import models as health_models
from app.modules.legal import models as legal_models
from app.modules.metering import models as metering_models
from app.modules.netgw import models as netgw_models
from app.modules.nodes import models as nodes_models
from app.modules.notify import models as notify_models
from app.modules.orchestrator import models as orchestrator_models
from app.modules.orgs import models as orgs_models
from app.modules.publicip import models as publicip_models
from app.modules.services import models as services_models
from app.modules.tickets import models as tickets_models

__all__ = [
    "Base",
    "account_models",
    "adminapi_models",
    "audit",
    "billing_models",
    "catalog_models",
    "ceph_status",
    "customimages_models",
    "fabric_models",
    "health_models",
    "legal_models",
    "metering_models",
    "netgw_models",
    "nodes_models",
    "notify_models",
    "orchestrator_models",
    "orgs_models",
    "outbox",
    "platform_config",
    "publicip_models",
    "ratelimit",
    "services_models",
    "tickets_models",
    "workerstate",
]
