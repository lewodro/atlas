import { build } from "esbuild";
import { mkdir, writeFile, readdir, unlink } from "node:fs/promises";
await mkdir("web/assets", { recursive: true });
for (const file of await readdir("web/assets")) {
  if (/^(chunk|memory|markdown)-[A-Z0-9]+\.js$/.test(file))
    await unlink("web/assets/" + file);
}
const result = await build({
  entryPoints: { personal: "web/personal/main.tsx" },
  bundle: true,
  format: "esm",
  outdir: "web",
  splitting: true,
  chunkNames: "assets/[name]-[hash]",
  minify: true,
  target: ["es2022"],
  jsx: "automatic",
  loader: { ".woff2": "file", ".woff": "file", ".ttf": "file" },
  assetNames: "assets/[name]-[hash]",
  metafile: true,
  define: { "process.env.NODE_ENV": '"production"' },
});
await mkdir("dist", { recursive: true });
await writeFile(
  "dist/personal-metafile.json",
  JSON.stringify(result.metafile, null, 2),
);
console.log(
  "Personal built; emitted JavaScript bytes:",
  Object.entries(result.metafile.outputs)
    .filter(([p]) => p.endsWith(".js"))
    .reduce((n, [, v]) => n + v.bytes, 0),
);
