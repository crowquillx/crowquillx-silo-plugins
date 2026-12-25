#!/usr/bin/env python3

import argparse
import copy
import http.client
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

FORM_CONTROLS = {f"ADMIN_FORM_CONTROL_{name}": value for value, name in enumerate(
    ("UNSPECIFIED", "TEXT", "TEXTAREA", "PASSWORD", "NUMBER", "SWITCH", "SELECT", "MULTI_SELECT")
)}

SHA256 = re.compile(r"^[0-9a-f]{64}$")
VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[.-][0-9A-Za-z.-]+)?$")


def fetch_json(url: str, attempts: int = 4, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "crowquillx-silo-plugins"})
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            # Client errors other than rate limiting will not fix themselves.
            if error.code < 500 and error.code != 429 or attempt == attempts - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
            # Runners occasionally lose their connection to GitHub briefly.
            if attempt == attempts - 1:
                raise
        sleep(5 * 2**attempt)
    raise AssertionError("unreachable")


def load_sources(path: Path) -> list[dict[str, str]]:
    document = json.loads(path.read_text())
    sources = document.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError("sources.json must contain a non-empty sources array")
    required = {"plugin_id", "repo_url", "index_url"}
    optional = {"deprecated"}
    result: list[dict[str, str]] = []
    for source in sources:
        if not isinstance(source, dict) or not required <= set(source) <= required | optional:
            raise ValueError(f"source must contain {sorted(required)} and optionally {sorted(optional)}")
        if not all(isinstance(value, str) and value for value in source.values()):
            raise ValueError("source fields must be non-empty strings")
        if not source["repo_url"].startswith("https://github.com/"):
            raise ValueError(f"unsupported repository URL for {source['plugin_id']}")
        if not source["index_url"].startswith(source["repo_url"] + "/releases/"):
            raise ValueError(f"index URL is outside {source['repo_url']}")
        result.append(source)
    return result


def validate_entry(entry: Any, source: dict[str, str]) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise ValueError(f"catalog entry for {source['plugin_id']} is not an object")
    manifest = entry.get("manifest")
    binaries = entry.get("binaries")
    if not isinstance(manifest, dict) or not isinstance(binaries, dict):
        raise ValueError(f"catalog entry for {source['plugin_id']} lacks manifest or binaries")
    if manifest.get("plugin_id") != source["plugin_id"]:
        raise ValueError(f"source returned unexpected plugin ID {manifest.get('plugin_id')!r}")
    if entry.get("repo_url") != source["repo_url"]:
        raise ValueError(f"repository URL mismatch for {source['plugin_id']}")
    version = manifest.get("version")
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError(f"invalid version for {source['plugin_id']}")
    if manifest.get("silo_api_version") != "v1":
        raise ValueError(f"unsupported Silo API version for {source['plugin_id']}")

    platforms = manifest.get("supported_platforms")
    if not isinstance(platforms, list) or not platforms:
        raise ValueError(f"no supported platforms for {source['plugin_id']}")
    platform_keys: set[str] = set()
    for platform in platforms:
        if not isinstance(platform, dict) or not isinstance(platform.get("os"), str) or not isinstance(platform.get("arch"), str):
            raise ValueError(f"invalid supported platform for {source['plugin_id']}")
        platform_keys.add(f"{platform['os']}/{platform['arch']}")
    if platform_keys != set(binaries):
        raise ValueError(f"binary platforms do not match manifest for {source['plugin_id']}")

    release_prefix = source["repo_url"] + "/releases/download/"
    for platform, binary in binaries.items():
        if not isinstance(binary, dict):
            raise ValueError(f"invalid binary for {source['plugin_id']} {platform}")
        url = binary.get("url")
        checksum = binary.get("checksum")
        if not isinstance(url, str) or not url.startswith(release_prefix):
            raise ValueError(f"binary URL is outside {source['repo_url']} for {platform}")
        if not isinstance(checksum, str) or not SHA256.fullmatch(checksum):
            raise ValueError(f"invalid binary checksum for {source['plugin_id']} {platform}")
    # Silo checks a release's Sigstore bundle when the entry names one, and
    # expects it to come from the tag of the catalog's version.
    if "bundle_url" in entry:
        expected = f"{release_prefix}v{version}/plugin.sigstore.json"
        if entry["bundle_url"] != expected:
            raise ValueError(f"bundle URL for {source['plugin_id']} must be {expected}")
    # Silo's repository reader uses encoding/json, whose protobuf enum fields
    # require numbers. Runtime manifests may use protojson's symbolic names.
    normalized = copy.deepcopy(entry)
    for scope in ("global_config_schema", "user_config_schema"):
        for schema in normalized["manifest"].get(scope, []):
            for field in (schema.get("admin_form") or {}).get("fields", []):
                control = field.get("control")
                if isinstance(control, str):
                    if control not in FORM_CONTROLS:
                        raise ValueError(f"unknown admin form control {control!r}")
                    field["control"] = FORM_CONTROLS[control]
    if "deprecated" in source:
        mark_deprecated(normalized["manifest"], source["deprecated"])
    return normalized


def mark_deprecated(manifest: dict[str, Any], notice: str) -> None:
    # Silo has no deprecation field, so the notice goes into the text the
    # catalog shows. Installs use the binary's own manifest and are unaffected.
    presentation = manifest.setdefault("presentation", {})
    name = presentation.get("display_name") or manifest["plugin_id"]
    presentation["display_name"] = f"{name} (Deprecated)"
    presentation["summary"] = f"Deprecated: {notice}"
    description = presentation.get("description_markdown")
    presentation["description_markdown"] = f"**Deprecated.** {notice}" + (f"\n\n{description}" if description else "")


def aggregate(sources: list[dict[str, str]], fetcher: Callable[[str], dict[str, Any]] = fetch_json) -> dict[str, Any]:
    plugins: list[dict[str, Any]] = []
    seen: set[str] = set()
    for source in sources:
        plugin_id = source["plugin_id"]
        if plugin_id in seen:
            raise ValueError(f"duplicate configured plugin ID {plugin_id}")
        source_index = fetcher(source["index_url"])
        entries = source_index.get("plugins") if isinstance(source_index, dict) else None
        if not isinstance(entries, list):
            raise ValueError(f"source index for {plugin_id} lacks a plugins array")
        matches = [
            entry
            for entry in entries
            if isinstance(entry, dict)
            and isinstance(entry.get("manifest"), dict)
            and entry["manifest"].get("plugin_id") == plugin_id
        ]
        if len(matches) != 1:
            raise ValueError(f"source index for {plugin_id} must contain exactly one matching entry")
        plugins.append(validate_entry(matches[0], source))
        seen.add(plugin_id)
    plugins.sort(key=lambda entry: entry["manifest"]["plugin_id"])
    return {"plugins": plugins}


def render_catalog(sources_path: Path) -> str:
    catalog = aggregate(load_sources(sources_path))
    return json.dumps(catalog, indent=2, sort_keys=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Aggregate trusted Silo plugin repository indexes")
    parser.add_argument("--sources", type=Path, default=Path("sources.json"))
    parser.add_argument("--output", type=Path, default=Path("repository.json"))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    try:
        rendered = render_catalog(args.sources)
        if args.check:
            if not args.output.exists() or args.output.read_text() != rendered:
                print(f"{args.output} is not current", file=sys.stderr)
                return 1
        else:
            args.output.write_text(rendered)
    except (OSError, ValueError, json.JSONDecodeError, http.client.HTTPException) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
