"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const { createProjectItemLocator } = require("../premiere-project-items");
const { ProjectItemCache } = require("../project-item-cache");

const normalizePath = (value) => String(value).replace(/\\/g, "/").toLowerCase();

function mediaItem(mediaPath) {
  return { kind: "clip", mediaPath };
}

function folder(children) {
  return { kind: "folder", children };
}

const asClip = (item) => (item && item.kind === "clip" ? { getMediaFilePath: async () => item.mediaPath } : null);
const asFolder = (item) => (item && item.kind === "folder" ? { getItems: async () => item.children } : null);

function project(root, { onImport } = {}) {
  return {
    getRootItem: async () => root,
    importFiles: async (paths, ...rest) => (onImport ? onImport(paths, ...rest) : false)
  };
}

test("findProjectItemByPath walks nested bins and normalizes paths", async () => {
  const target = mediaItem("synthetic/media/B.bin");
  const root = folder([mediaItem("synthetic/media/a.bin"), folder([folder([target])])]);
  const locator = createProjectItemLocator({ asClip, asFolder, normalizePath });
  assert.equal(await locator.findProjectItemByPath(project(root), "SYNTHETIC\\media\\b.bin"), target);
  assert.equal(await locator.findProjectItemByPath(project(root), "synthetic/media/c.bin"), null);
});

test("a cyclic project tree does not loop", async () => {
  const root = folder([]);
  root.children.push(root);
  const locator = createProjectItemLocator({ asClip, asFolder, normalizePath });
  assert.equal(await locator.findProjectItemByPath(project(root), "synthetic/none.bin"), null);
});

test("host cast errors are treated as a non-matching item", async () => {
  const root = folder([{ kind: "broken" }, mediaItem("synthetic/ok.bin")]);
  const throwingClip = (item) => {
    if (item.kind === "broken") throw new Error("cast failed");
    return asClip(item);
  };
  const locator = createProjectItemLocator({ asClip: throwingClip, asFolder, normalizePath });
  assert.equal((await locator.findProjectItemByPath(project(root), "synthetic/ok.bin")).mediaPath, "synthetic/ok.bin");
});

test("a stale cache entry is checked again and replaced", async () => {
  const fresh = mediaItem("synthetic/a.bin");
  const root = folder([fresh]);
  const cache = new ProjectItemCache(normalizePath);
  const locator = createProjectItemLocator({ asClip, asFolder, normalizePath, cache, getProjectKey: async () => "project-fixture" });
  cache.useProject("project-fixture");
  cache.markInitialized();
  cache.set("synthetic/a.bin", mediaItem("synthetic/other.bin"));
  const result = await locator.getOrImportProjectItem(project(root), "synthetic/a.bin");
  assert.equal(result.item, fresh);
  assert.equal(result.imported, false);
  assert.equal(cache.diagnostics().fallbacks, 1);
});

test("a missing item is imported into the root bin and found again", async () => {
  const root = folder([]);
  let importArgs = null;
  const host = project(root, {
    onImport: (paths, suppressUi, bin, asNumberedStills) => {
      importArgs = { paths, suppressUi, bin, asNumberedStills };
      root.children.push(mediaItem(paths[0]));
      return true;
    }
  });
  const locator = createProjectItemLocator({ asClip, asFolder, normalizePath });
  const result = await locator.getOrImportProjectItem(host, "synthetic/new.bin");
  assert.equal(result.imported, true);
  assert.equal(result.item.mediaPath, "synthetic/new.bin");
  assert.deepEqual(importArgs, { paths: ["synthetic/new.bin"], suppressUi: true, bin: root, asNumberedStills: false });
});

test("import failures report codes without the media path", async () => {
  const locator = createProjectItemLocator({ asClip, asFolder, normalizePath });
  const rejected = project(folder([]), { onImport: () => false });
  await assert.rejects(locator.getOrImportProjectItem(rejected, "synthetic/private-name.bin"), (error) => error.code === "PROJECT_IMPORT_FAILED" && !error.message.includes("private-name"));
  const vanished = project(folder([]), { onImport: () => true });
  await assert.rejects(locator.getOrImportProjectItem(vanished, "synthetic/private-name.bin"), { code: "PROJECT_ITEM_NOT_FOUND_AFTER_IMPORT" });
  await assert.rejects(locator.getOrImportProjectItem(vanished, ""), { code: "MEDIA_PATH_INVALID" });
});
