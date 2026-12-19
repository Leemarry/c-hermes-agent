from sqlalchemy import event, inspect as sa_inspect
from sqlalchemy.orm import Session, with_loader_criteria

from app.core.tenant import get_current_tenant_id, is_tenant_bypassed
from app.models.tenant import TenantScopedMixin


@event.listens_for(Session, "do_orm_execute")
def _apply_tenant_criteria(execute_state) -> None:
    if is_tenant_bypassed() or execute_state.execution_options.get("tenant_bypass", False):
        return
    if execute_state.is_column_load or execute_state.is_relationship_load:
        return
    if not (
        execute_state.is_select
        or execute_state.is_update
        or execute_state.is_delete
    ):
        return
    tenant_id = get_current_tenant_id()
    execute_state.statement = execute_state.statement.options(
        with_loader_criteria(
            TenantScopedMixin,
            lambda cls: cls.tenant_id == tenant_id,
            include_aliases=True,
        )
    )


@event.listens_for(Session, "before_flush")
def _populate_and_protect_tenant_id(session, flush_context, instances) -> None:
    tenant_id = get_current_tenant_id()
    for obj in session.new:
        if not isinstance(obj, TenantScopedMixin):
            continue
        if obj.tenant_id is None:
            obj.tenant_id = tenant_id
        elif obj.tenant_id != tenant_id:
            raise ValueError("tenant_id does not match active tenant")
    for obj in session.dirty.union(session.deleted):
        if not isinstance(obj, TenantScopedMixin):
            continue
        state = sa_inspect(obj)
        if state.attrs.tenant_id.history.has_changes():
            raise ValueError("tenant_id is immutable")
        if state.dict.get("tenant_id") != tenant_id:
            raise ValueError("tenant_id does not match active tenant")
