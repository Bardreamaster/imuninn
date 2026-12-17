// Build-time reader for the iPhone dimensions pages (/iphone-dimensions/ and one page per model).
// The data is protocol/frames/iphone-frames.json, the same file the 3D viewer fetches at runtime;
// this module only turns it into the numbers people look for (distances from the body edges, bump
// height, overall thickness) so every page carries them as plain, indexable HTML.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const root = resolve(process.cwd(), "..");
export const DATA = JSON.parse(readFileSync(resolve(root, "protocol/frames/iphone-frames.json"), "utf8"));
export const MODELS_MANIFEST = JSON.parse(readFileSync(resolve(process.cwd(), "public/parameter-definition/models/manifest.json"), "utf8"));

// URLs. The page moved from /parameter-definition/ on 2026-12-14 (public/_redirects keeps the old
// address working); the data and model files keep their old paths so existing links stay valid.
export const BASE = { zh: "/iphone-dimensions/", en: "/en/iphone-dimensions/" };
export const DATA_URL = "/parameter-definition/iphone-frames.json";
export const MODELS_URL = "/parameter-definition/models/";
export const SITE = "https://imuninn.projects.weijinqi.com";

/** Model keys, newest drawing first (the same order as the viewer's model list). */
export const KEYS = Object.keys(DATA.models).sort((a, b) =>
  DATA.models[b].drawing.sheet_date.localeCompare(DATA.models[a].drawing.sheet_date) || a.localeCompare(b));

export const pageUrl = (lang, key) => BASE[lang] + (key ? `${key}/` : "");
export const mm = (v) => (Math.round(v * 100) / 100).toFixed(2);

/**
 * Plain-language numbers for one model. All positions in iphone-frames.json are in the device
 * frame (origin at the display centre on the front glass, +X right edge, +Y top, +Z out of the
 * screen). Here they become distances from the body edges, the way a case or mount designer
 * measures: rear parts as seen from the back (device +X is then on the viewer's left), front
 * parts as seen from the front.
 */
export function describe(key) {
  const m = DATA.models[key];
  const o = m.outline, da = m.display_active_area;
  const left = -(da.width / 2 + da.left), right = left + o.width;
  const top = da.height / 2 + da.top, bottom = top - o.height;
  const back = (p) => ({ fromTop: top - p[1], fromLeft: right - p[0], fromBottom: p[1] - bottom, fromRight: p[0] - left });
  const front = (p) => ({ fromTop: top - p[1], fromLeft: p[0] - left });

  const rear = [];
  for (const role of ["main", "ultra_wide", "telephoto"]) {
    const cam = m.cameras[role];
    if (!cam) continue;
    const frame = m.frames[cam.frame];
    rear.push({ role, ...back(frame.origin), diameter: cam.window_diameter, cone: cam.keepout_cone_deg });
  }
  const extras = Object.entries(m.extras || {})
    .filter(([, e]) => e.position_in_body)
    .map(([name, e]) => ({ name, ...(e.position_in_body[2] < -1 ? back(e.position_in_body) : front(e.position_in_body)),
      facing: e.position_in_body[2] < -1 ? "back" : "front", diameter: e.diameter }));
  const fc = m.frames.cam_front_optical;
  const ms = m.frames.magsafe;
  const files = MODELS_MANIFEST.models[key]?.files || {};
  return {
    key, m, name: m.name, year: m.drawing.sheet_date.slice(0, 4),
    width: o.width, height: o.height, thickness: o.thickness,
    bump: m.rear_heights_from_back.camera_glass, plateau: m.rear_heights_from_back.camera_plateau,
    totalThickness: o.thickness + m.rear_heights_from_back.camera_glass,
    display: { width: da.width, height: da.height, left: da.left, top: da.top,
      right: o.width - da.width - da.left, bottom: o.height - da.height - da.top,
      diagonalIn: Math.hypot(da.width, da.height) / 25.4 },
    rear, extras,
    front: { ...front(fc.origin), estimated: fc.provenance === "estimated" },
    magsafe: { ...back(ms.origin), diameter: ms.diameter },
    files: Object.fromEntries(Object.entries(files).map(([f, v]) => [f, { href: MODELS_URL + v.path, bytes: v.bytes }])),
    reviewed: m.review?.dimensions === "human",
  };
}

/** Neighbouring models for "see also" links: same generation first, then the next newer/older. */
export function related(key) {
  const gen = (k) => (k.match(/^iphone-(\d+)/) || [])[1];
  const same = KEYS.filter((k) => k !== key && gen(k) && gen(k) === gen(key));
  const i = KEYS.indexOf(key);
  const near = [KEYS[i - 1], KEYS[i + 1]].filter((k) => k && !same.includes(k));
  return [...same, ...near];
}

// ---------- page titles, descriptions and structured data ----------

const ld = (json) => ({ tag: "script", attrs: { type: "application/ld+json" }, content: JSON.stringify(json).replace(/</g, "\\u003c") });
const HUB_NAME = { zh: "iPhone 尺寸与摄像头位置", en: "iPhone dimensions & camera positions" };
// Google's Dataset rich results want description, license and creator on every Dataset node,
// nested ones (hasPart / isPartOf) included. The data ships in the repo, so it carries the repo's
// licence (MIT OR Apache-2.0).
const LICENSE = ["https://spdx.org/licenses/MIT.html", "https://spdx.org/licenses/Apache-2.0.html"];
const CREATOR = { "@type": "Person", name: "WEI Jinqi", url: "https://github.com/Bardreamaster" };
const datasetCommon = { license: LICENSE, creator: CREATOR, isAccessibleForFree: true };

function modelDescription(lang, d) {
  const zh = lang === "zh";
  const roles = d.rear.map((c) => (zh ? { main: "主摄", ultra_wide: "超广角", telephoto: "长焦" } : { main: "main", ultra_wide: "ultra-wide", telephoto: "telephoto" })[c.role]);
  const size = `${mm(d.width)} × ${mm(d.height)} × ${mm(d.thickness)} mm`;
  return zh
    ? `${d.name} 机身 ${size}，镜头凸起 ${mm(d.bump)} mm。${roles.join("、")}、闪光灯、MagSafe 和前摄到边缘的距离，取自 Apple 尺寸图，可 3D 查看并下载 glb / URDF / MJCF。`
    : `The ${d.name} measures ${size}, with a ${mm(d.bump)} mm camera bump. Distances from the edges to the ${roles.join(", ")} cameras, flash, MagSafe and front camera, from Apple's drawing, in 3D, with glb / URDF / MJCF downloads.`;
}

export function hubMeta(lang) {
  const n = KEYS.length;
  const zh = lang === "zh";
  const title = zh ? `iPhone 尺寸与摄像头位置：全部 ${n} 款机型数据和 3D 模型` : `iPhone dimensions & camera positions for all ${n} models, with 3D models`;
  const description = hubDescription(lang);
  const url = SITE + pageUrl(lang);
  const head = [ld({
    "@context": "https://schema.org", "@type": "Dataset",
    name: HUB_NAME[lang], description, url, inLanguage: zh ? "zh-CN" : "en",
    keywords: zh ? ["iPhone 尺寸", "iPhone 尺寸图", "iPhone 摄像头位置", "iPhone 镜头凸起", "MagSafe 位置", "手机壳设计", "iPhone 3D 模型", "URDF"]
      : ["iPhone dimensions", "iPhone dimensional drawing", "iPhone camera position", "camera bump", "MagSafe position", "case design", "iPhone 3D model", "URDF", "MJCF"],
    ...datasetCommon,
    isBasedOn: KEYS.map((k) => DATA.models[k].drawing.url),
    variableMeasured: ["width", "height", "thickness", "camera bump height", "camera positions", "MagSafe centre", "display active area"],
    distribution: [{ "@type": "DataDownload", encodingFormat: "application/json", contentUrl: SITE + DATA_URL }],
    hasPart: KEYS.map((k) => ({ "@type": "Dataset", name: `${DATA.models[k].name} ${zh ? "尺寸" : "dimensions"}`,
      description: modelDescription(lang, describe(k)), url: SITE + pageUrl(lang, k), ...datasetCommon })),
  })];
  return { title, description, head };
}

function hubDescription(lang) {
  const n = KEYS.length;
  return lang === "zh"
    ? `iPhone 12 到 18 Pro、Air、16e、SE 共 ${n} 款机型的机身尺寸、镜头凸起高度、摄像头 / 闪光灯 / MagSafe 位置，取自 Apple 尺寸图，可 3D 查看并下载 glb、URDF、MJCF。`
    : `Body size, camera bump height and the positions of every camera, the flash and MagSafe for ${n} iPhone models (12 to 18 Pro, Air, 16e, SE), from Apple's dimensional drawings, in 3D, with glb, URDF and MJCF downloads.`;
}

export function modelMeta(lang, key) {
  const d = describe(key);
  const zh = lang === "zh";
  const title = zh ? `${d.name} 尺寸、摄像头位置与 3D 模型` : `${d.name} dimensions, camera positions & 3D model`;
  const description = modelDescription(lang, d);
  const url = SITE + pageUrl(lang, key);
  const FORMATS = { glb: "model/gltf-binary", urdf: "application/xml", mjcf: "application/xml" };
  const head = [
    ld({
      "@context": "https://schema.org", "@type": "Dataset",
      name: title, description, url, inLanguage: zh ? "zh-CN" : "en",
      keywords: [d.name, ...(zh ? ["尺寸", "尺寸图", "摄像头位置", "镜头凸起", "MagSafe", "3D 模型"] : ["dimensions", "dimensional drawing", "camera position", "camera bump", "MagSafe", "3D model"])],
      ...datasetCommon,
      isBasedOn: d.m.drawing.url,
      isPartOf: { "@type": "Dataset", name: HUB_NAME[lang], description: hubDescription(lang), url: SITE + pageUrl(lang), ...datasetCommon },
      distribution: Object.entries(d.files).map(([f, v]) => ({ "@type": "DataDownload", name: f.toUpperCase(), encodingFormat: FORMATS[f], contentUrl: SITE + v.href })),
    }),
    ld({
      "@context": "https://schema.org", "@type": "BreadcrumbList",
      itemListElement: [
        { "@type": "ListItem", position: 1, name: "iMuninn", item: SITE + (zh ? "/" : "/en/") },
        { "@type": "ListItem", position: 2, name: HUB_NAME[lang], item: SITE + pageUrl(lang) },
        { "@type": "ListItem", position: 3, name: d.name, item: url },
      ],
    }),
  ];
  return { title, heading: zh ? `${d.name} 尺寸与摄像头位置` : `${d.name} dimensions & camera positions`, description, head };
}
