"""Embed the texts of a JSON list file that no given cache has yet. Prints counts only, never a text.

    python -B embed_new.py --url http://127.0.0.1:11434/v1 --texts <list.json> --out <vectors.json>
                           [--have <cache.json> ...]

The output is {"model": "bge-m3", "vectors": {exact text: [floats]}}; texts already in it, or in a --have cache,
are not embedded again (the --have caches are only read).
"""
import argparse
import json
import os
import urllib.request


def embed(url, texts):
    request = urllib.request.Request(url.rstrip("/") + "/embeddings",
                                     data=json.dumps({"model": "bge-m3", "input": texts}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=600) as response:
        data = json.loads(response.read().decode("utf-8"))["data"]
    return [item["embedding"] for item in sorted(data, key=lambda item: item["index"])]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--texts", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--have", nargs="*", default=[])
    args = parser.parse_args()
    with open(args.texts, encoding="utf-8") as handle:
        texts = list(dict.fromkeys(json.load(handle)))
    known = set()
    for path in args.have:
        with open(path, encoding="utf-8") as handle:
            known.update(json.load(handle)["vectors"])
    cache = {"model": "bge-m3", "vectors": {}}
    if os.path.exists(args.out):
        with open(args.out, encoding="utf-8") as handle:
            cache = json.load(handle)
    vectors = cache["vectors"]
    todo = [t for t in texts if t not in vectors and t not in known]
    for start in range(0, len(todo), 32):
        batch = todo[start:start + 32]
        for text, vector in zip(batch, embed(args.url, batch)):
            vectors[text] = vector
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(cache, handle, ensure_ascii=False)
    print("texts %d, already had %d, embedded %d, cache now %d" % (
        len(texts), len(texts) - len(todo), len(todo), len(vectors)))


if __name__ == "__main__":
    main()
