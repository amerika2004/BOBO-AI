"""Download selected official language documentation into the local coding library."""
import concurrent.futures
import json
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "data" / "code-docs"
SOURCES = {
    "python": ("https://raw.githubusercontent.com/python/cpython/3.12/Doc/tutorial/",
               "controlflow.rst datastructures.rst classes.rst modules.rst errors.rst inputoutput.rst"),
    "javascript": ("https://raw.githubusercontent.com/mdn/content/main/files/en-us/web/javascript/guide/",
                   "functions/index.md grammar_and_types/index.md control_flow_and_error_handling/index.md working_with_objects/index.md using_promises/index.md indexed_collections/index.md"),
    "typescript": ("https://raw.githubusercontent.com/microsoft/TypeScript-Website/v2/packages/documentation/copy/en/handbook-v2/",
                   "Basics.md Everyday%20Types.md More%20on%20Functions.md Type%20Manipulation/Generics.md Classes.md Modules.md"),
    "rust": ("https://raw.githubusercontent.com/rust-lang/book/main/src/",
             "ch03-01-variables-and-mutability.md ch03-03-how-functions-work.md ch04-01-what-is-ownership.md ch05-01-defining-structs.md ch06-01-defining-an-enum.md ch08-01-vectors.md"),
    "csharp": ("https://raw.githubusercontent.com/dotnet/docs/main/docs/csharp/",
               "fundamentals/types/index.md fundamentals/types/classes.md fundamentals/types/built-in-types.md asynchronous-programming/async-scenarios.md"),
    "go": ("https://go.dev/doc/", "effective_go.html"),
    "cpp": ("https://raw.githubusercontent.com/cplusplus/draft/main/source/",
            "basic.tex classes.tex expressions.tex"),
    "kotlin": ("https://raw.githubusercontent.com/JetBrains/kotlin-web-site/master/docs/topics/",
               "basic-syntax.md functions.md classes.md generics.md"),
}
LICENSES = {
    "python": "https://docs.python.org/3/license.html",
    "javascript": "https://github.com/mdn/content/blob/main/LICENSE.md",
    "typescript": "https://github.com/microsoft/TypeScript-Website/blob/v2/LICENSE",
    "rust": "https://github.com/rust-lang/book",
    "csharp": "https://github.com/dotnet/docs/blob/main/LICENSE",
    "go": "https://github.com/golang/go/blob/master/LICENSE",
    "cpp": "https://github.com/cplusplus/draft",
    "kotlin": "https://github.com/JetBrains/kotlin-web-site/blob/master/LICENSE",
}


def download(item):
    language, base, name = item
    url = base + name
    with urlopen(Request(url, headers={"User-Agent": "BoboAI documentation installer"}), timeout=45) as response:
        content = response.read(2_000_001)
    if len(content) > 2_000_000:
        raise ValueError("Document exceeds size limit")
    folder = DEST / language
    folder.mkdir(parents=True, exist_ok=True)
    filename = name.replace("/", "_").replace("%20", "_")
    (folder / filename).write_bytes(content)
    return {"language": language, "file": language + "/" + filename,
            "source": url, "license": LICENSES[language]}


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    items = [(lang, base, name) for lang, (base, names) in SOURCES.items()
             for name in names.split()]
    records, failures = [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(download, item): item for item in items}
        for future in concurrent.futures.as_completed(futures):
            try:
                records.append(future.result())
            except Exception as exc:
                failures.append((futures[future], str(exc)))
    (DEST / "manifest.json").write_text(json.dumps(sorted(records, key=lambda x: x["file"]),
                                                   ensure_ascii=False, indent=2), encoding="utf-8")
    import sys
    sys.path.insert(0, str(ROOT / "src"))
    from jarvis.coding_docs import build_index
    build_index(DEST)
    print(f"Downloaded {len(records)} documents. Failed: {len(failures)}")
    for failure in failures:
        print(failure)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
