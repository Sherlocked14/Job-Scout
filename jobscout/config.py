from pathlib import Path

import yaml

from jobscout.models import Company, Settings


def load_settings(path: Path = Path("config/settings.yaml")) -> Settings:
    return Settings(**yaml.safe_load(path.read_text()))


def load_companies(path: Path = Path("config/companies.yaml")) -> list[Company]:
    return [Company(**c) for c in yaml.safe_load(path.read_text()) or []]
