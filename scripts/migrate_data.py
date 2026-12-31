"""Export or import BoboAI memory and tasks for a selected profile."""
import argparse
import json
from pathlib import Path

from jarvis.memory import MemoryStore
from jarvis.portable import export_data, import_data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("export", "import"))
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--file", type=Path, required=True)
    args = parser.parse_args()
    store = MemoryStore(args.database, owner_id=args.profile)
    if args.operation == "export":
        with args.file.open("x", encoding="utf-8") as output:
            json.dump(export_data(store), output, ensure_ascii=False, indent=2)
    else:
        data = json.loads(args.file.read_text(encoding="utf-8"))
        print(import_data(store, data))


if __name__ == "__main__":
    main()
