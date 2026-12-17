# RHOAI disconnected additional images sync

On a 3.7 or 3.8 notebooks branch, a change to `manifests/rhoai/base/params.env` updates the
3.6 and 3.7 workbench images on the disconnected list for that same branch.

Example for `rhoai-3.7-ea.1`:

1. `manifests/rhoai/base/params.env` changes on `red-hat-data-services/notebooks` `rhoai-3.7-ea.1`.
2. [`.github/workflows/sync-rhoai-disconnected-images.yaml`](../.github/workflows/sync-rhoai-disconnected-images.yaml) runs.
3. The script keeps `odh-workbench-*-ubi9-3-6` and `*-ubi9-3-7` pins and ignores every other key.
4. Those pull specs are written to `rhoai-disconnected-images.yaml` on `red-hat-data-services/rhoai-additional-images` `rhoai-3.7-ea.1`, under the 3.6 and 3.7 sections.
5. A pull request is opened when those lines changed. A `params.env` edit that does not change a 3.6 or 3.7 workbench pin does not open one.

The same steps apply to `rhoai-3.7`, `rhoai-3.7-ea.2`, `rhoai-3.8`, `rhoai-3.8-ea.1`, `rhoai-3.8-ea.2`, and `rhoai-3.8EA1`. The branch list is [`ci/rhoai_disconnected_sync_map.yaml`](../ci/rhoai_disconnected_sync_map.yaml). `rhoai-3.6` and older branches are not in it.

A list line is edited only when the nearest preceding comment is a 3.6 or 3.7 section. Training, Ray, pipeline, 3.5, 3.4, and 2025 lines stay as they are. A missing section is inserted before the 3.5 section. If the yaml file does not exist yet, the sync creates it with the 3.6 and 3.7 sections.

The workflow runs in `red-hat-data-services/notebooks`. It needs the `RHOAI_ADDITIONAL_IMAGES_SYNC_TOKEN` secret there, with contents and pull-request write on `rhoai-additional-images`.

## Local dry-run

```bash
git clone https://github.com/red-hat-data-services/rhoai-additional-images.git /tmp/rhoai-additional-images
git -C /tmp/rhoai-additional-images checkout rhoai-3.7-ea.1

uv run scripts/sync_rhoai_disconnected_images.py \
  --notebook-branch rhoai-3.7-ea.1 \
  --params manifests/rhoai/base/params.env \
  --disconnected-yaml /tmp/rhoai-additional-images/rhoai-disconnected-images.yaml \
  --dry-run
```
