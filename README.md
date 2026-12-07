# Crowquillx Silo Plugins

A catalog of Silo plugins maintained by [crowquillx](https://github.com/crowquillx).

## Install

1. Open **Administration → Plugins → Catalog** in Silo.
2. Under **Repositories**, select **Add** and enter this URL:

```text
https://raw.githubusercontent.com/crowquillx/crowquillx-silo-plugins/main/repository.json
```

3. Install a plugin from the catalog. Open its settings under **Installed** and follow the setup instructions in its README.

| Plugin | What it does |
| --- | --- |
| [Theme Songs](https://github.com/crowquillx/silo-theme-songs) | Downloads movie and series themes, and anime openings and endings, as MP3. |
| [AniList Sync](https://github.com/crowquillx/silo-anilist-sync) | Syncs anime watch history with AniList. |
| [ShokoAnime VFS](https://github.com/crowquillx/silo-shoko-plugin) | Builds a library from your Shoko groups, with metadata, artwork and theme songs. |

## Build

Requires Python 3. Plugin sources are listed in `sources.json`.

```sh
python3 -m unittest discover -s tests
python3 scripts/update_catalog.py
```

The output is `repository.json`. Each plugin's release workflow refreshes the catalog as soon as the release is published. A scheduled run also checks for releases, but GitHub runs it only every few hours.

## Acknowledgments

- [Silo Server](https://github.com/Silo-Server/silo-server) for the plugin platform.

[MIT license](LICENSE).
