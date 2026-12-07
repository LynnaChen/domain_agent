"""Framework-free capability definitions, provider configuration and consumer."""
from dataclasses import dataclass
from typing import Protocol

from radar5.legacy.domain_types import DecisionEvent, ResearchMove, TurnDirective
from radar5.legacy.harness import Session, configure_domain


class Lookup(Protocol):
    def lookup(self, subject: str) -> tuple[str, ...]: ...



class DomainCapability(Protocol):
    def assess(self, session: Session) -> TurnDirective: ...
    def methods(self) -> str: ...
    def open_turn(self, session: Session, turn_id: str) -> bool: ...
    def finish(self, session: Session, reason: str) -> dict: ...
    def step(self, session: Session, move: ResearchMove, *, call_id: str, turn_id=None) -> DecisionEvent: ...


class ResearchRuntime(Protocol):
    def research(self, subject: str) -> str: ...


@dataclass(frozen=True)
class Profile:
    retrieval: str
    memory: str
    domain: str = "five-dimension"


@dataclass(frozen=True)
class Services:
    retrieval: Lookup
    memory: Lookup
    domain: DomainCapability


class EmptyLookup:
    def lookup(self, subject: str) -> tuple[str, ...]:
        return ()


@dataclass(frozen=True)
class FixtureLookup:
    records: dict[str, tuple[str, ...]]

    def lookup(self, subject: str) -> tuple[str, ...]:
        return self.records.get(subject, ())


def compose(profile: Profile) -> Services:
    catalog = {
        "retrieval": {"off": EmptyLookup, "text": lambda: FixtureLookup({"甲": ("doc:mar",)}),
                      "graph": lambda: FixtureLookup({"甲": ("doc:mar", "doc:annex")})},
        "memory": {"off": EmptyLookup, "dossier": lambda: FixtureLookup({"甲": ("gap:model",)})},
    }
    def bind(capability, provider):
        if provider not in catalog[capability]:
            raise ValueError(f"Unknown {capability} provider: {provider}")
        return catalog[capability][provider]()
    return Services(bind("retrieval", profile.retrieval), bind("memory", profile.memory),
                    configure_domain(profile.domain))


def collect(services: Services, subject: str) -> dict:
    return {"sources": services.retrieval.lookup(subject),
            "history": services.memory.lookup(subject)}


def run_research(runtime: ResearchRuntime, subject: str) -> str:
    return runtime.research(subject)
