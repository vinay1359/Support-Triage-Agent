"""Operator-invoked downloads. Importing this module does not provision assets."""

from runtime_assets import embedding_identity


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Explicitly provision the pinned embedding model and NLTK punkt_tab assets.")
    parser.add_argument("--download", action="store_true", help="Allow asset downloads for this invocation")
    args = parser.parse_args()
    if not args.download:
        parser.print_help()
        return

    identity = embedding_identity()
    from huggingface_hub import snapshot_download
    import nltk

    snapshot_download(repo_id=identity["model"], revision=identity["revision"])
    if not nltk.download("punkt_tab", raise_on_error=True):
        raise RuntimeError("NLTK punkt_tab provisioning failed.")
    from runtime_assets import load_embedder, require_tokenizer
    load_embedder()
    require_tokenizer()
    print("The pinned embedding model and punkt_tab assets are ready for offline runtime use.")


if __name__ == "__main__":
    main()
