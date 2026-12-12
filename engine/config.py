"""config/ 아래 버전 파일을 읽는다."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .models import Factor, Gate, Persona, Scenario

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"


@dataclass
class Config:
    gates: list[Gate]
    legal_question: str
    factors: list[Factor]
    weight_rule: dict[str, float]
    personas: list[Persona]
    settings: dict[str, Any]
    versions: dict[str, int]

    def persona(self, pid: str) -> Persona:
        for p in self.personas:
            if p.id == pid:
                return p
        raise KeyError(pid)

    def weight_for(self, n_factors: int, relation: str = "direct") -> float:
        w = self.weight_rule
        mult = w.get("relation_multiplier", {}).get(relation, 1.0)
        return round(min(w["base"] + w["per_factor"] * n_factors, w["max"]) * mult, 3)


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_config(
    gates: str = "gates.v2.yaml",
    factors: str = "factors.v2.yaml",
    personas: str = "personas.v1.json",
    settings: str = "settings.v1.yaml",
    config_dir: Path = CONFIG_DIR,
) -> Config:
    g = _read_yaml(config_dir / gates)
    fa = _read_yaml(config_dir / factors)
    with (config_dir / personas).open(encoding="utf-8") as f:
        pe = json.load(f)
    se = _read_yaml(config_dir / settings)
    return Config(
        gates=[Gate(**x) for x in g["gates"]],
        legal_question=g["legal_check"]["question"],
        factors=[Factor(**x) for x in fa["factors"]],
        weight_rule=fa["weight"],
        personas=[Persona(**x) for x in pe["personas"]],
        settings=se,
        versions={
            "gates": g["version"],
            "factors": fa["version"],
            "personas": pe["version"],
            "settings": se["version"],
        },
    )


def load_scenario(path: str | Path) -> Scenario:
    return Scenario(**_read_yaml(Path(path)))
