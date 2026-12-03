"""Named adapter identities. Game-specific semantics can be added incrementally."""

from dataclasses import dataclass

from spawnforge.core.interfaces import FormatCapabilities
from spawnforge.core.validation import ObjectSchema


@dataclass(frozen=True)
class AdapterDescriptor:
    adapter_id: str
    display_name: str
    capabilities: FormatCapabilities = FormatCapabilities(can_import_text=True)
    object_schema: ObjectSchema = ObjectSchema()


BUILTIN_ADAPTERS = (
    AdapterDescriptor("soc", "Shadow of Chernobyl"),
    AdapterDescriptor("clear-sky", "Clear Sky"),
    AdapterDescriptor("cop", "Call of Pripyat"),
    AdapterDescriptor("coc", "Call of Chernobyl"),
    AdapterDescriptor("anomaly", "Anomaly"),
    AdapterDescriptor("custom-xray", "Custom X-Ray"),
)
