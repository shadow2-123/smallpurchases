from pathlib import Path

from documents.parser import DocumentParser


SAMPLES_DIR = Path("samples")


def print_results(
    title: str,
    values: list[str],
) -> None:
    if not values:
        print(f"{title}: None")
        return

    for i, value in enumerate(values, 1):
        print(f"{title} {i}: {value}")


def main() -> None:
    parser = DocumentParser()

    files = sorted(
        path
        for path in SAMPLES_DIR.iterdir()
        if path.suffix.lower() in {".doc", ".docx"}
    )

    for path in files:
        print("=" * 100)
        print(path.name)

        try:
            result = parser.parse(path.read_bytes(), path.name)
            print_results("TERM", result.delivery_terms)
            print_results("PLACE", result.delivery_places)

        except Exception as e:
            print(f"ERROR: {type(e).__name__}: {e}")

    print("=" * 100)
    print(f"Проверено файлов: {len(files)}")


if __name__ == "__main__":
    main()