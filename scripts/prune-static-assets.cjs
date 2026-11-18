const fs = require("fs");
const path = require("path");

const projectRoot = path.resolve(__dirname, "..");
const staticDir = path.join(projectRoot, "web", "static");
const assetsDir = path.join(staticDir, "assets");
const entryHtml = path.join(staticDir, "index.html");

if (!fs.existsSync(assetsDir) || !fs.existsSync(entryHtml)) {
  process.exit(0);
}

const keep = new Set();
const queue = [entryHtml];
const visited = new Set();

function addAsset(assetName) {
  const cleanName = assetName.split(/[?#]/, 1)[0];
  const assetPath = path.join(assetsDir, cleanName);
  if (fs.existsSync(assetPath) && !keep.has(assetPath)) {
    keep.add(assetPath);
    if (/\.(?:html|js|css)$/i.test(assetPath)) {
      queue.push(assetPath);
    }
  }
}

function collectReferences(filePath) {
  if (visited.has(filePath)) return;
  visited.add(filePath);

  const content = fs.readFileSync(filePath, "utf8");
  for (const match of content.matchAll(/\/static\/assets\/([^"'\s<>)]+)/g)) {
    addAsset(match[1]);
  }
  for (const match of content.matchAll(/(?:\/static\/assets\/|(?:assets|\.)\/)?([A-Za-z0-9_.-]+\.(?:js|css|png|jpe?g|svg|webp|woff2?))/g)) {
    addAsset(match[1]);
  }
}

while (queue.length > 0) {
  collectReferences(queue.shift());
}

for (const entry of fs.readdirSync(assetsDir)) {
  const assetPath = path.join(assetsDir, entry);
  if (!keep.has(assetPath)) {
    fs.rmSync(assetPath, { recursive: true, force: true });
  }
}
