from __future__ import annotations

from pathlib import Path

import pandas as pd


def main() -> None:
    path = Path("data/input/villes.ods")
    path.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(
        [
            {"nom_ville": "Lyon", "code_insee": "69123", "precision": ""},
            {"nom_ville": "Annecy", "code_insee": "74010", "precision": "PC"},
            {"nom_ville": "Grenoble", "code_insee": "38185", "precision": "STANDARD"},
            {"nom_ville": "Chambery", "code_insee": "73065", "precision": "TPC"},
        ]
    )
    with pd.ExcelWriter(path, engine="odf") as writer:
        df.to_excel(writer, index=False, sheet_name="villes")
    print(f"Fichier exemple ecrit: {path}")


if __name__ == "__main__":
    main()
