"""GPU model normalisation: SKU input / nvidia-smi / lspci / GFD label / fake injection → canonical
short name, None when unrecognised; plus the per-model capability tables (MIG profiles, whole-card
passthrough).

Rules: RTX consumer cards = RTX<digits><suffix>; multi-capacity families append -{vram}G when the
VRAM is known, otherwise the family name only; single-capacity cards (T4/L4/L40S/A10/GB10 ...) take
the family name; CMP mining cards become CMP<digits>HX; GA100 is a model only with its VRAM
(GA100-64G), the bare name is the die codename lspci prints for several cards.
"""

import re
from dataclasses import dataclass

_MULTI_VRAM_FAMILIES = frozenset({"A100", "A800", "H100", "H800", "H200", "V100", "GA100"})
#: Multi-capacity families whose bare name (no VRAM) is not a model.
_VRAM_REQUIRED_FAMILIES = frozenset({"GA100"})

_PLAIN_FAMILIES = frozenset(
    {"T4", "L4", "L20", "L40", "L40S", "A10", "A16", "A30", "A40", "H20", "B200", "GB200", "GB10"}
)

_NOISE = frozenset({"NVIDIA", "CORPORATION", "GEFORCE", "TESLA", "QUADRO", "GRAPHICS", "DEVICE"})
_FORM = frozenset({"SXM", "SXM2", "SXM4", "SXM5", "PCIE", "NVL", "HBM2", "HBM2E", "HBM3", "OEM"})
# NVIDIA devices that are not GPUs but carry a GPU family in their lspci name (HGX NVSwitch bridges:
# "GA100 [A100 NVSwitch]"): such a name is never a card model.
_NOT_A_GPU_RE = re.compile(r"NVSWITCH", re.IGNORECASE)

DEFAULT_VRAM_GB: dict[str, int] = {
    "RTX3090": 24,
    "RTX4090": 24,
    "RTX4090D": 24,
    "RTX5090": 32,
    "A10": 24,
    "A100-40G": 40,
    "A100-80G": 80,
    "A800-80G": 80,
    "H100-80G": 80,
    "H20": 96,
    "H200-141G": 141,
    "L4": 24,
    "L20": 48,
    "L40": 48,
    "L40S": 48,
    "T4": 16,
    "V100-16G": 16,
    "V100-32G": 32,
    "CMP170HX": 8,
    "GB10": 96,
    "GA100-64G": 64,
    "A30": 24,
    "H100-94G": 94,
    "B200": 180,
    "GB200": 186,
}

_RTX_RE = re.compile(r"\bRTX\s*(\d{3,4})\s*(TI|SUPER|D)?\b")
_CMP_RE = re.compile(r"\bCMP\s*(\d{2,3})\s*HX\b")
_FAMILY_RE = re.compile(r"\b(GA100|[AHLBV]\d{2,4}S?|GB\d{2,3}|T4)\b")
_VRAM_RE = re.compile(r"\b(\d{2,3})\s*GB?\b")


def canonical_gpu_model(raw: str | None) -> str | None:
    """Normalise to canonical; None when unrecognised or not a GPU (NVSwitch)."""
    if not raw or _NOT_A_GPU_RE.search(raw):
        return None
    text = raw.strip()
    m = re.search(r"\[([^\]]+)\]", text)
    if m:
        text = m.group(1)
    text = re.sub(r"[-_]", " ", text).upper()
    text = re.sub(r"\(.*?\)", " ", text)
    tokens = [t for t in text.split() if t and t not in _NOISE]
    vram: int | None = None
    kept: list[str] = []
    for t in tokens:
        if t in _FORM:
            continue
        mv = _VRAM_RE.fullmatch(t)
        if mv:
            vram = int(mv.group(1))
            continue
        kept.append(t)
    flat = " ".join(kept)

    m = _RTX_RE.search(flat)
    if m:
        return f"RTX{m.group(1)}{m.group(2) or ''}"
    m = _CMP_RE.search(flat)
    if m:
        return f"CMP{m.group(1)}HX"

    m = _FAMILY_RE.search(flat)
    if m:
        family = m.group(1)
        if family in _MULTI_VRAM_FAMILIES:
            if vram:
                return f"{family}-{vram}G"
            return None if family in _VRAM_REQUIRED_FAMILIES else family
        if family in _PLAIN_FAMILIES:
            return family
    return None


def qualify_gpu_model(canonical: str | None, vram_gb: int) -> str | None:
    """Append the VRAM to a bare multi-capacity family name (H100 + 80 → H100-80G); anything else
    is returned unchanged."""
    if canonical and vram_gb > 0 and canonical in _MULTI_VRAM_FAMILIES:
        return f"{canonical}-{vram_gb}G"
    return canonical


@dataclass(frozen=True)
class MigProfile:
    """One uniform MIG layout: every card of the model cut into `slices_per_gpu` equal instances."""

    name: str
    slices_per_gpu: int
    vram_gb: int
    compute_pct: int


def _profiles(compute_total: int, *rows: tuple[str, int, int]) -> tuple[MigProfile, ...]:
    """(name, slices per card, VRAM GB) rows → profiles; compute_pct = the leading `<n>g` of the
    name over the card's compute slices, as a rounded percentage."""
    return tuple(
        MigProfile(
            name=name,
            slices_per_gpu=slices,
            vram_gb=vram,
            compute_pct=round(100 * int(name.split("g", 1)[0]) / compute_total),
        )
        for name, slices, vram in rows
    )


_A100_80G_PROFILES = _profiles(
    7, ("1g.10gb", 7, 10), ("1g.20gb", 4, 20), ("2g.20gb", 3, 20), ("3g.40gb", 2, 40)
)

#: Uniform MIG layouts offered per canonical model (NVIDIA MIG User Guide, "Supported MIG
#: Profiles"); layouts with one instance per card and the `+me` / `+gfx` variants are left out.
#: A model is MIG-capable exactly when it has a row here.
MIG_PROFILES: dict[str, tuple[MigProfile, ...]] = {
    "A30": _profiles(4, ("1g.6gb", 4, 6), ("2g.12gb", 2, 12)),
    "A100-40G": _profiles(
        7, ("1g.5gb", 7, 5), ("1g.10gb", 4, 10), ("2g.10gb", 3, 10), ("3g.20gb", 2, 20)
    ),
    "A100-80G": _A100_80G_PROFILES,
    "H100-80G": _A100_80G_PROFILES,
    "H100-94G": _profiles(
        7, ("1g.12gb", 7, 12), ("1g.24gb", 4, 24), ("2g.24gb", 3, 24), ("3g.47gb", 2, 47)
    ),
    "H200-141G": _profiles(
        7, ("1g.18gb", 7, 18), ("1g.35gb", 4, 35), ("2g.35gb", 3, 35), ("3g.71gb", 2, 71)
    ),
    "B200": _profiles(
        7, ("1g.23gb", 7, 23), ("1g.45gb", 4, 45), ("2g.45gb", 3, 45), ("3g.90gb", 2, 90)
    ),
    "GB200": _profiles(
        7, ("1g.23gb", 7, 23), ("1g.47gb", 4, 47), ("2g.47gb", 3, 47), ("3g.93gb", 2, 93)
    ),
}


def mig_profiles(canonical: str | None) -> tuple[MigProfile, ...]:
    """Layouts offered for the canonical model; empty when it has none (bare family names and
    unrecognised models included)."""
    return MIG_PROFILES.get(canonical or "", ())


def mig_profile(canonical: str | None, name: str | None) -> MigProfile | None:
    """The named layout of the model, None when the model or the name is not in the table."""
    return next((p for p in mig_profiles(canonical) if p.name == name), None)


def supports_mig(canonical: str | None) -> bool:
    """Whether the canonical model is cut by MIG: it has a row in MIG_PROFILES (fail-closed for
    unrecognised models and for families without a published profile table)."""
    return bool(mig_profiles(canonical))


def mig_family(canonical: str | None) -> bool:
    """Whether the name is a bare family whose VRAM-qualified models are in MIG_PROFILES (A100,
    H100, H200): such a name needs its VRAM before it can be shared."""
    if not canonical or canonical in MIG_PROFILES:
        return False
    return any(key.startswith(f"{canonical}-") for key in MIG_PROFILES)


# Families that can be passed through whole (kata pool): discrete data-centre boards and RTX cards
# by prefix. Grace superchip integrated GPUs (GB10 / GB200) are excluded, see
# deploy/cluster/runbooks/hardware-notes.md.
PASSTHROUGH_CAPABLE_FAMILIES = frozenset(
    {
        "A10",
        "A16",
        "A30",
        "A40",
        "A100",
        "A800",
        "B200",
        "H20",
        "H100",
        "H200",
        "H800",
        "L4",
        "L20",
        "L40",
        "L40S",
        "T4",
        "V100",
    }
)


def supports_passthrough(canonical: str | None) -> bool:
    """Whether the canonical model can be passed through whole to a VM; unrecognised (None) is
    always False (fail-closed)."""
    if not canonical:
        return False
    family = canonical.split("-")[0]
    return family.startswith("RTX") or family in PASSTHROUGH_CAPABLE_FAMILIES


def model_matches(sku_model: str | None, node_model: str | None) -> bool:
    """Canonical match: equal, or the SKU names only the family while the node carries a VRAM suffix
    (A100 matches A100-80G); not the other way round."""
    if not sku_model or not node_model:
        return False
    if sku_model == node_model:
        return True
    return node_model.startswith(f"{sku_model}-")


def default_vram_gb(canonical: str | None) -> int:
    return DEFAULT_VRAM_GB.get(canonical or "", 0)
