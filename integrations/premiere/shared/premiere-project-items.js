"use strict";

/**
 * Find a Premiere project item by its media path, importing the file only when
 * no item for it exists. Host casts are injected so the walk runs in Node.js:
 *
 *   asClip(item)   -> an object with getMediaFilePath(), or null
 *   asFolder(item) -> an object with getItems(), or null
 *   asBin(item)    -> the bin to import into (defaults to the root item)
 *
 * A cached item is reused only after its media path is read again and still
 * matches. The walk keeps a visited set and a depth limit so a malformed tree
 * cannot loop. Error messages never contain the media path; callers attach it
 * where they can show it safely.
 */

const DEFAULT_MAX_DEPTH = 64;

function itemError(code, message) {
  return Object.assign(new Error(message), { code });
}

async function safeCall(fn) {
  try {
    return await fn();
  } catch (error) {
    return undefined;
  }
}

function createProjectItemLocator({ asClip, asFolder, asBin = (item) => item, normalizePath, cache = null, getProjectKey = null, maxDepth = DEFAULT_MAX_DEPTH } = {}) {
  if (typeof asClip !== "function" || typeof asFolder !== "function") throw new TypeError("asClip and asFolder are required");
  if (typeof normalizePath !== "function") throw new TypeError("normalizePath is required");

  async function mediaPathOf(item) {
    const clip = await safeCall(() => asClip(item));
    if (!clip || typeof clip.getMediaFilePath !== "function") return null;
    const mediaPath = await safeCall(() => clip.getMediaFilePath());
    return typeof mediaPath === "string" && mediaPath ? mediaPath : null;
  }

  async function childrenOf(item) {
    const folder = await safeCall(() => asFolder(item));
    if (!folder || typeof folder.getItems !== "function") return [];
    const children = await safeCall(() => folder.getItems());
    return Array.isArray(children) ? children : [];
  }

  // Depth-first walk; visit(item, mediaPath) returns true to stop early.
  async function walk(project, visit) {
    const root = await project.getRootItem();
    const seen = new Set();
    const stack = [{ item: root, depth: 0 }];
    while (stack.length) {
      const { item, depth } = stack.pop();
      if (!item || seen.has(item) || depth > maxDepth) continue;
      seen.add(item);
      const mediaPath = await mediaPathOf(item);
      if (mediaPath && (await visit(item, mediaPath))) return;
      const children = await childrenOf(item);
      for (let index = children.length - 1; index >= 0; index -= 1) stack.push({ item: children[index], depth: depth + 1 });
    }
  }

  async function findProjectItemByPath(project, mediaPath) {
    const target = normalizePath(mediaPath);
    let found = null;
    await walk(project, (item, itemPath) => {
      if (normalizePath(itemPath) !== target) return false;
      found = item;
      return true;
    });
    return found;
  }

  async function itemMatchesPath(item, mediaPath) {
    if (!item) return false;
    const itemPath = await mediaPathOf(item);
    return Boolean(itemPath) && normalizePath(itemPath) === normalizePath(mediaPath);
  }

  async function primeCache(project) {
    if (!cache) return;
    await walk(project, (item, itemPath) => {
      cache.set(itemPath, item);
      return false;
    });
    cache.markInitialized();
  }

  async function useProjectCache(project) {
    if (!cache) return;
    if (typeof getProjectKey !== "function") throw new TypeError("getProjectKey is required when a cache is given");
    cache.useProject(await getProjectKey(project));
    if (!cache.diagnostics().initialized) await primeCache(project);
  }

  async function getOrImportProjectItem(project, mediaPath) {
    if (typeof mediaPath !== "string" || !mediaPath) throw itemError("MEDIA_PATH_INVALID", "media path must be a non-empty string");
    await useProjectCache(project);
    let item = cache ? cache.get(mediaPath) : null;
    if (item && !(await itemMatchesPath(item, mediaPath))) {
      cache.markFallback();
      item = null;
    }
    if (!item) item = await findProjectItemByPath(project, mediaPath);
    if (item) {
      if (cache) cache.set(mediaPath, item);
      return { item, imported: false };
    }

    const bin = await asBin(await project.getRootItem());
    if (!bin) throw itemError("PROJECT_BIN_UNAVAILABLE", "the project root bin could not be read");
    if (typeof project.importFiles !== "function") throw itemError("PROJECT_IMPORT_UNAVAILABLE", "project.importFiles is required");
    const accepted = await project.importFiles([mediaPath], true, bin, false);
    if (!accepted) throw itemError("PROJECT_IMPORT_FAILED", "Premiere did not import the media file");
    item = await findProjectItemByPath(project, mediaPath);
    if (!item) throw itemError("PROJECT_ITEM_NOT_FOUND_AFTER_IMPORT", "the imported media file was not found in the project");
    if (cache) cache.set(mediaPath, item);
    return { item, imported: true };
  }

  return { findProjectItemByPath, getOrImportProjectItem, itemMatchesPath, primeCache };
}

module.exports = { createProjectItemLocator };
