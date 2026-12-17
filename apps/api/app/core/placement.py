"""Capacity model of a node and the fit of an instance on it: pure functions, no I/O.

A Room is what one node still offers new instances; a Demand is what one instance needs; a Hold is
what a placed instance takes. Admission places against rooms built from the node inventory minus
the allocation ledger, so the scheduler only binds the Pod to the node (and, in the shared pool,
the cards) already chosen.

Units per pool: dedicated cards and MIG slices are counted; a shared card is 100 compute points,
its memory and the number of containers its device plugin lets share it, each split per card.
CPU, memory and scratch disk are what the node's kubelet offers Pods minus what the platform's
own Pods request there.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from app.core.gpu_adapter import POOL_CPU, POOL_HAMI, POOL_KATA, POOL_MIG, cpu_placement_pools
from app.core.gpu_models import model_matches
from app.core.k8s.base import INSTANCE_SCRATCH_GI as SCRATCH_GI, kata_runtime_class_for

#: Compute points of one shared card.
CARD_POINTS = 100


@dataclass(frozen=True)
class Demand:
    """What one instance needs. pools are the pools it may land in, preferred first; gpus counts
    cards (or MIG slices of mig_profile), 0 = a CPU instance; points and vram_mb are per card and
    only read in the shared pool."""

    pools: tuple[str, ...]
    cpu_m: int
    mem_mi: int
    gpus: int = 0
    gpu_model: str | None = None
    points: int = CARD_POINTS
    vram_mb: int = 0
    mig_profile: str | None = None
    arch: str | None = None
    fabric_vf: bool = False


def build_demand(
    spec: Mapping[str, Any],
    gpu_count: int,
    *,
    side_vcpu_cap: int,
    overheads: Mapping[str, Mapping[str, int]],
    fabric_vf: bool = False,
) -> Demand:
    """The demand of an instance with this SKU snapshot (the keys of Instance.spec). The SKU's
    vCPU and memory are per card; a dedicated instance adds its RuntimeClass overhead
    (overheads: class → {"cpu_m", "mem_mi"}); a CPU instance of at most side_vcpu_cap cores may
    also land on a shared GPU node."""
    per_card = max(1, gpu_count)
    cpu_m = int(spec["vcpu"]) * per_card * 1000
    mem_mi = int(spec["mem_gb"]) * per_card * 1024
    arch = spec.get("image_arch")
    if gpu_count == 0:
        pools = cpu_placement_pools(int(spec["vcpu"]), side_vcpu_cap)
        return Demand(pools=pools, cpu_m=cpu_m, mem_mi=mem_mi, arch=arch)
    pool = str(spec.get("pool_label") or POOL_CPU)
    model = spec.get("gpu_model_selector")
    if pool == POOL_KATA:
        overhead = overheads.get(kata_runtime_class_for(model), {})
        cpu_m += int(overhead.get("cpu_m", 0))
        mem_mi += int(overhead.get("mem_mi", 0))
    return Demand(
        pools=(pool,),
        cpu_m=cpu_m,
        mem_mi=mem_mi,
        gpus=gpu_count,
        gpu_model=model,
        points=int(spec.get("gpu_cores_pct") or CARD_POINTS),
        vram_mb=int(spec.get("vram_gb") or 0) * 1024,
        mig_profile=spec.get("mig_profile"),
        arch=arch,
        fabric_vf=fabric_vf,
    )


@dataclass(frozen=True)
class Hold:
    """What a placed instance takes on its node; cards are the shared cards it sits on."""

    node: str
    pool: str
    cpu_m: int
    mem_mi: int
    gpus: int = 0
    points: int = CARD_POINTS
    vram_mb: int = 0
    cards: tuple[str, ...] = ()
    fabric_vf: bool = False


@dataclass
class Card:
    """Free share of one shared card: compute points, memory, and the containers it still
    takes."""

    uuid: str
    points: int
    vram_mb: int
    slots: int


@dataclass
class Room:
    """What is free on one node. gpus are free dedicated cards or free slices of mig_profile;
    cards are the shared cards. side_cpu_m / side_mem_mi bound CPU instances on a GPU node
    (None = the whole node)."""

    node: str
    pool: str
    cpu_m: int
    mem_mi: int
    disk_gi: int
    gpu_model: str | None = None
    arch: str | None = None
    gpus: int = 0
    mig_profile: str | None = None
    cards: list[Card] = field(default_factory=list)
    fabric_vfs: int = 0
    side_cpu_m: int | None = None
    side_mem_mi: int | None = None

    def copy(self) -> "Room":
        return replace(self, cards=[replace(c) for c in self.cards])

    def free_gpu_units(self) -> int:
        """Free cards, slices, or compute points of the shared cards."""
        if self.pool == POOL_HAMI:
            return sum(max(0, c.points) for c in self.cards)
        return max(0, self.gpus)


def fit(room: Room, demand: Demand) -> Hold | None:
    """The hold the instance would take on the node, None when it does not fit. Shared cards are
    taken emptiest first, so instances spread over the cards of a node."""
    if room.pool not in demand.pools:
        return None
    if demand.arch and room.arch != demand.arch:
        return None
    if demand.cpu_m > room.cpu_m or demand.mem_mi > room.mem_mi or room.disk_gi < SCRATCH_GI:
        return None
    if demand.fabric_vf and room.fabric_vfs < 1:
        return None
    hold = Hold(
        node=room.node,
        pool=room.pool,
        cpu_m=demand.cpu_m,
        mem_mi=demand.mem_mi,
        fabric_vf=demand.fabric_vf,
    )
    if demand.gpus == 0:
        if room.side_cpu_m is not None and (
            demand.cpu_m > room.side_cpu_m or demand.mem_mi > (room.side_mem_mi or 0)
        ):
            return None
        return hold
    if not model_matches(demand.gpu_model, room.gpu_model):
        return None
    if room.pool == POOL_HAMI:
        free = sorted(
            (
                c
                for c in room.cards
                if c.slots > 0 and c.points >= demand.points and c.vram_mb >= demand.vram_mb
            ),
            key=lambda c: (-c.points, -c.vram_mb, c.uuid),
        )
        if len(free) < demand.gpus:
            return None
        return replace(
            hold,
            gpus=demand.gpus,
            points=demand.points,
            vram_mb=demand.vram_mb,
            cards=tuple(c.uuid for c in free[: demand.gpus]),
        )
    if room.pool == POOL_MIG and room.mig_profile != demand.mig_profile:
        return None
    if room.gpus < demand.gpus:
        return None
    return replace(hold, gpus=demand.gpus)


def take(room: Room, hold: Hold) -> None:
    """Subtract a hold from its node's room."""
    _apply(room, hold, -1)


def give(room: Room, hold: Hold) -> None:
    """Return a hold to its node's room."""
    _apply(room, hold, 1)


def _apply(room: Room, hold: Hold, sign: int) -> None:
    room.cpu_m += sign * hold.cpu_m
    room.mem_mi += sign * hold.mem_mi
    room.disk_gi += sign * SCRATCH_GI
    room.fabric_vfs += sign * int(hold.fabric_vf)
    if hold.gpus == 0:
        if room.side_cpu_m is not None:
            room.side_cpu_m += sign * hold.cpu_m
            room.side_mem_mi = (room.side_mem_mi or 0) + sign * hold.mem_mi
        return
    if hold.cards:
        held = set(hold.cards)
        for card in room.cards:
            if card.uuid in held:
                card.points += sign * hold.points
                card.vram_mb += sign * hold.vram_mb
                card.slots += sign
        return
    room.gpus += sign * hold.gpus


def _times(free: int, each: int) -> int | None:
    """How often each goes into free; None when nothing is asked."""
    return free // each if each > 0 else None


def _card_units(card: Card, demand: Demand) -> int:
    bounds = (card.slots, _times(card.points, demand.points), _times(card.vram_mb, demand.vram_mb))
    return max(0, min(b for b in bounds if b is not None))


def units(room: Room, demand: Demand) -> int:
    """How many instances of the demand the room takes at once."""
    if fit(room, demand) is None:
        return 0
    if room.pool == POOL_HAMI and demand.gpus > 1:
        scratch = room.copy()
        count = 0
        while (hold := fit(scratch, demand)) is not None:
            take(scratch, hold)
            count += 1
        return count
    bounds = [
        room.disk_gi // SCRATCH_GI,
        _times(room.cpu_m, demand.cpu_m),
        _times(room.mem_mi, demand.mem_mi),
    ]
    if demand.fabric_vf:
        bounds.append(room.fabric_vfs)
    if demand.gpus == 0:
        if room.side_cpu_m is not None:
            bounds.append(_times(room.side_cpu_m, demand.cpu_m))
            bounds.append(_times(room.side_mem_mi or 0, demand.mem_mi))
    elif room.pool == POOL_HAMI:
        bounds.append(sum(_card_units(card, demand) for card in room.cards))
    else:
        bounds.append(room.gpus // demand.gpus)
    return max(0, min(b for b in bounds if b is not None))


def choose(rooms: Iterable[Room], demand: Demand, *, last: Collection[str] = ()) -> Hold | None:
    """The hold on the best node: a node named in last only when no other fits, then the
    preferred pool, then the node with the least free GPU units and CPU, so large requests keep
    finding an empty node."""
    best: tuple[tuple[bool, int, int, int, str], Hold] | None = None
    for room in rooms:
        hold = fit(room, demand)
        if hold is None:
            continue
        key = (
            room.node in last,
            demand.pools.index(room.pool),
            room.free_gpu_units(),
            room.cpu_m,
            room.node,
        )
        if best is None or key < best[0]:
            best = (key, hold)
    return best[1] if best else None
