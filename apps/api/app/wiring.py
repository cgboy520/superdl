"""Cross-module runtime wiring: outbox handlers (invoice hand-off included) + inventory provider
+ billing edge listeners + the allocation ledger's transition listener + organization membership
listeners + public IP transition listener; shared by the serve / worker entry points."""


def wire_modules() -> None:
    """Run the wiring (idempotent)."""
    from app.modules.billing import invoice_dispatch as _invoice_dispatch  # noqa: F401
    from app.modules.billing.edge_listener import register_billing_edge_listener
    from app.modules.catalog import prewarm as _prewarm  # noqa: F401
    from app.modules.catalog.inventory import register_inventory_provider
    from app.modules.customimages import handlers as _custom_image_handlers  # noqa: F401
    from app.modules.netgw import handlers as _netgw_handlers  # noqa: F401
    from app.modules.netgw.service import register_org_listeners
    from app.modules.nodes import handlers as _node_handlers  # noqa: F401
    from app.modules.notify import service as _notify_service  # noqa: F401
    from app.modules.orchestrator import handlers as _handlers  # noqa: F401
    from app.modules.orchestrator.placement import register_listener as register_placement_listener
    from app.modules.orchestrator.service import estimate_available_many
    from app.modules.orgs import service as _orgs_service  # noqa: F401
    from app.modules.publicip import handlers as _public_ip_handlers  # noqa: F401
    from app.modules.publicip.service import register_listeners as register_public_ip_listeners
    from app.modules.services import handlers as _service_handlers  # noqa: F401
    from app.modules.services.service import register_service_listeners

    register_inventory_provider(estimate_available_many)
    register_billing_edge_listener()
    register_placement_listener()
    register_service_listeners()
    register_org_listeners()
    register_public_ip_listeners()
