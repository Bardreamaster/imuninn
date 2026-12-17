// Copy docs/** (plus protocol/README.md and imuninn.proto) into src/content/docs with
// Starlight frontmatter and fixed relative links. Runs before build/dev.
//
//   docs/<section>/NN-name.md  -> src/content/docs/<section>/name.md        (root locale, zh-CN)
//   docs/en/<section>/NN-name.md -> src/content/docs/en/<section>/name.md   (English)
//   generated pages (python/07-cli, python/08-api, protocol/messages) are English and are
//   copied into both locales.
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync, existsSync, copyFileSync, statSync } from "node:fs";
import { basename, dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { DESCRIPTIONS, HOME, NAV_LABELS } from "./descriptions.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, "../..");
const docs = join(repo, "docs");
const out = resolve(here, "../src/content/docs");
const images = resolve(here, "../public/images");

const SECTIONS = ["start", "guides", "python", "web", "cpp", "protocol", "phone", "dev", "agents", "design"];
const GENERATED = new Set(["python/07-cli.md", "python/08-api.md", "protocol/messages.md"]);
const SKIP = new Set(["README.md"]);

/** "python/02-quickstart.md" -> "python/quickstart" */
function slugOf(rel) {
  return rel.replace(/\.md$/, "").replace(/(^|\/)\d+-/g, "$1").toLowerCase();
}

/** Resolve a relative .md link from a doc at `rel` to a site path. */
function linkFor(rel, target, hash, locale) {
  let t = target.replace(/^\.\//, "");
  const dir = dirname(rel);
  // climb ../ segments against the doc's directory (docs/ is the root)
  let base = dir;
  while (t.startsWith("../")) { t = t.slice(3); base = base === "." ? ".." : dirname(base); }
  const joined = base === "." ? t : base === ".." ? t.replace(/^(docs\/)?/, "") : join(base, t);
  if (/^(\.\.\/)?protocol\/README\.md$/.test(joined) || joined === "protocol/README.md") return `/${locale}protocol/${hash}`;
  if (joined === "protocol/imuninn.proto") return `/${locale}protocol/proto/${hash}`;
  let slug = slugOf(joined.replace(/^en\//, ""));
  if (slug.endsWith("/README") || slug.endsWith("/readme")) slug = slug.replace(/\/README$/i, "");
  if (slug === "README" || slug === "readme") return `/${locale}${hash}`;
  return `/${locale}${slug}/${hash}`;
}

/** Frontmatter line with the page's meta description for this locale, or null. */
function descriptionLine(slug, locale) {
  const d = DESCRIPTIONS[slug];
  const text = d && (locale === "en/" ? d.en : d.zh);
  return text ? `description: ${JSON.stringify(text)}` : null;
}

// Structured data (schema.org JSON-LD) for search engines, written into each page's frontmatter
// as a <script type="application/ld+json"> head entry. Only facts that are on the page go in:
// no ratings, no review counts.
const SITE = "https://imuninn.projects.weijinqi.com";
const SECTION_LABELS = {
  start: ["开始", "Get started"], guides: ["指南", "Guides"], python: ["Python 包", "Python package"],
  web: ["Web 查看器", "Web viewer"], cpp: ["C++ 库", "C++ library"], protocol: ["协议", "Protocol"],
  phone: ["手机端", "Phone apps"], agents: ["Agent", "Agents"],
};
/** YAML frontmatter lines for one JSON-LD block. "<" is escaped so the JSON can never close the script tag. */
function jsonLdHead(graph) {
  const json = JSON.stringify({ "@context": "https://schema.org", "@graph": graph }).replace(/</g, "\\u003c");
  return `head:\n  - tag: script\n    attrs:\n      type: application/ld+json\n    content: ${JSON.stringify(json)}`;
}
/** Markdown inline syntax -> plain text, for structured-data strings. */
const plain = (s) => s.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/[`*]/g, "").trim();
/** JSON-LD for a docs page: the article, its breadcrumb, and an FAQ when the page has "**Question?** answer" lines. */
function pageJsonLd(slug, locale, title, text) {
  const d = DESCRIPTIONS[slug];
  if (!d) return null;   // unlisted (private) pages get no structured data
  const en = locale === "en/";
  const url = `${SITE}/${locale}${slug}/`;
  const home = `${SITE}/${locale}`;
  const sec = slug.split("/")[0];
  const section = SECTION_LABELS[sec];
  // Sections have no index page: the section crumb links to the section's first page (descriptions.mjs lists pages in sidebar order),
  // and is left out on that page itself. Google requires "item" on every crumb.
  const first = DESCRIPTIONS[sec] ? sec : Object.keys(DESCRIPTIONS).find((s) => s.startsWith(sec + "/"));
  const crumbs = [{ name: "iMuninn", item: home }];
  if (section && first && first !== slug) crumbs.push({ name: section[en ? 1 : 0], item: `${SITE}/${locale}${first}/` });
  crumbs.push({ name: title, item: url });
  const graph = [
    {
      "@type": "TechArticle", headline: title, description: en ? d.en : d.zh, url, inLanguage: en ? "en" : "zh-CN",
      isPartOf: { "@type": "WebSite", name: "iMuninn", url: home },
      about: { "@type": "SoftwareApplication", name: "iMuninn", url: SITE + "/" },
    },
    {
      "@type": "BreadcrumbList",
      itemListElement: crumbs.map((c, i) => ({ "@type": "ListItem", position: i + 1, name: c.name, item: c.item })),
    },
  ];
  const faq = [...text.matchAll(/^\*\*(.+?[?？])\*\*\s*(.+)$/gm)];
  if (faq.length) {
    graph.push({
      "@type": "FAQPage",
      mainEntity: faq.map((m) => ({ "@type": "Question", name: plain(m[1]), acceptedAnswer: { "@type": "Answer", text: plain(m[2]) } })),
    });
  }
  return jsonLdHead(graph);
}
/** JSON-LD for the landing page: the app itself, its source code and the site. */
function homeJsonLd(locale) {
  const en = locale === "en/";
  const h = en ? HOME.en : HOME.zh;
  return jsonLdHead([
    {
      "@type": "SoftwareApplication", name: "iMuninn", description: h.description, url: `${SITE}/${locale}`,
      applicationCategory: "DeveloperApplication", operatingSystem: "iOS, Android",
      offers: { "@type": "Offer", price: "0", priceCurrency: "USD" },
      downloadUrl: "https://apps.apple.com/app/id6832343388",
      installUrl: "https://apps.apple.com/app/id6832343388",
      isAccessibleForFree: true,
      license: "https://github.com/Bardreamaster/imuninn/blob/main/LICENSE-MIT",
      image: `${SITE}/og.jpg`,
      sameAs: ["https://github.com/Bardreamaster/imuninn", "https://pypi.org/project/imuninn/", "https://apps.apple.com/app/id6832343388"],
    },
    {
      "@type": "SoftwareSourceCode", name: "imuninn", codeRepository: "https://github.com/Bardreamaster/imuninn",
      programmingLanguage: ["Python", "C++", "TypeScript", "Swift", "Kotlin"],
      license: "https://github.com/Bardreamaster/imuninn/blob/main/LICENSE-APACHE",
    },
    { "@type": "WebSite", name: "iMuninn", url: `${SITE}/${locale}`, inLanguage: en ? "en" : "zh-CN" },
  ]);
}

const emitted = new Set();   // site paths that exist in this build (filled in the first pass)

function convert(rel, text, locale) {
  const m = text.match(/^#\s+(.+)$/m);
  let title = m ? m[1].trim() : basename(rel, ".md");
  title = title.replace(/^\d+\s*·\s*/, "");
  if (m) text = text.replace(m[0], "").trimStart();
  text = text.replace(/^<!--.*?-->\s*/s, "");
  text = text.replace(/\[([^\]]*)\]\(([^)\s]+?\.md)(#[^)]*)?\)/g, (all, label, p, hash = "") => {
    if (/^https?:/.test(p)) return all;
    const href = linkFor(rel, p, hash, locale);
    const key = href.split("#")[0].replace(/^\/en\//, "/");
    if (emitted.size && !emitted.has(key)) return label;   // target not published in this build: keep the words, drop the link
    return `[${label}](${href})`;
  });
  text = text.replace(/\]\(([^)\s]+\.(png|jpg|jpeg|svg))\)/g, (all, p) => `](/images/${basename(p)})`);
  const order = (basename(rel).match(/^(\d+)-/) || [])[1];
  const slug = rel === "protocol/README.md" ? "protocol" : slugOf(rel.replace(/^en\//, ""));
  const nav = NAV_LABELS[slug];
  const label = nav && (locale === "en/" ? nav.en : nav.zh);
  const sidebar = order || label
    ? ["sidebar:", order ? `  order: ${Number(order)}` : null, label ? `  label: ${JSON.stringify(label)}` : null].filter(Boolean).join("\n")
    : null;
  const fm = ["---", `title: "${title.replace(/"/g, '\\"')}"`, descriptionLine(slug, locale), pageJsonLd(slug, locale, title, text), sidebar, "---", ""]
    .filter(Boolean).join("\n");
  return fm + "\n" + text;
}

function walk(dir) {
  const files = [];
  if (!existsSync(dir)) return files;
  for (const f of readdirSync(dir)) {
    const p = join(dir, f);
    if (statSync(p).isDirectory()) { if (f !== "en" && !/^longrun-/.test(f) && f !== "icons") files.push(...walk(p)); continue; }
    files.push(p);
  }
  return files;
}

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
mkdirSync(images, { recursive: true });

let n = 0;
function sitePath(rel) { return `/${slugOf(rel.replace(/^en\//, ""))}/`; }
// first pass: what exists in this build
for (const section of SECTIONS) for (const src of walk(join(docs, section))) {
  if (src.endsWith(".md") && !SKIP.has(basename(src))) emitted.add(sitePath(relative(docs, src)));
}
emitted.add("/protocol/"); emitted.add("/protocol/proto/"); emitted.add("/");
function emit(rel, src, locale) {
  const slug = slugOf(rel.replace(/^en\//, ""));
  const dest = join(out, locale, `${slug}.md`);
  mkdirSync(dirname(dest), { recursive: true });
  writeFileSync(dest, convert(rel, readFileSync(src, "utf8"), locale));
  n++;
}

// root locale (Chinese) + generated pages into both locales
for (const section of SECTIONS) {
  for (const src of walk(join(docs, section))) {
    const rel = relative(docs, src);
    if (/\.(png|jpe?g|svg)$/.test(src)) { copyFileSync(src, join(images, basename(src))); continue; }
    if (!src.endsWith(".md") || SKIP.has(basename(src))) continue;
    emit(rel, src, "");
    if (GENERATED.has(rel)) emit(rel, src, "en/");
  }
}
// English translations
for (const src of walk(join(docs, "en"))) {
  if (!src.endsWith(".md") || SKIP.has(basename(src))) continue;
  emit(relative(docs, src), src, "en/");
}

// protocol spec (protocol/README.md, English in README.en.md) + raw .proto, both locales.
// The "[English](README.en.md)" / "[中文](README.md)" switch line is for GitHub; the site has its own.
const dropLangLine = (t) => t.replace(/^\[(English|中文)\]\(README(\.en)?\.md\)\s*\n/m, "");
const spec = dropLangLine(readFileSync(join(repo, "protocol/README.md"), "utf8"));
writeFileSync(join(out, "protocol.md"), convert("protocol/README.md", spec, "").replace(/^title: .*$/m, 'title: "协议规范"'));
const specEn = join(repo, "protocol/README.en.md");
if (existsSync(specEn)) {
  mkdirSync(join(out, "en"), { recursive: true });
  writeFileSync(join(out, "en/protocol.md"),
    convert("protocol/README.md", dropLangLine(readFileSync(specEn, "utf8")), "en/").replace(/^title: .*$/m, 'title: "Protocol specification"'));
}
const proto = readFileSync(join(repo, "protocol/imuninn.proto"), "utf8");
for (const locale of ["", "en/"]) {
  mkdirSync(join(out, locale, "protocol"), { recursive: true });
  writeFileSync(join(out, locale, "protocol/proto.md"), `---\ntitle: "imuninn.proto"\n${descriptionLine("protocol/proto", locale)}\n${pageJsonLd("protocol/proto", locale, "imuninn.proto", "")}\n---\n\n\`\`\`proto\n${proto}\n\`\`\`\n`);
}

// landing pages
const zhHome = `---
title: ${JSON.stringify(HOME.zh.title)}
description: ${JSON.stringify(HOME.zh.description)}
${homeJsonLd("")}
template: splash
hero:
  title: iMuninn
  tagline: 把手机变成机器人的感知终端：相机、IMU、ARKit / ARCore 位姿、LiDAR 深度，Protobuf 协议，Python / Web / C++ 接收。
  actions:
    - text: 开始使用
      link: /start/overview/
      icon: right-arrow
    - text: pip install imuninn
      link: /python/install/
      variant: minimal
---

import { Card, CardGrid, LinkCard } from '@astrojs/starlight/components';

## 三种接收方式

<CardGrid>
  <LinkCard title="Python 包" description="pip install imuninn：脚本、数据集、Rerun、MCAP、MCP。" href="/python/quickstart/" />
  <LinkCard title="Web 查看器" description="在浏览器里打开，不用安装。" href="/web/web-viewer/" />
  <LinkCard title="C++ 库" description="无依赖，实时控制程序直接链接。" href="/cpp/cpp-client/" />
</CardGrid>

<CardGrid stagger>
  <Card title="低延迟" icon="rocket">USB 直连：IMU 2.6 ms、位姿 39 ms、视频 49 ms；60 Hz 位姿 / 100 Hz IMU / 60 fps H.264 / 60 Hz 深度同时零丢包。</Card>
  <Card title="一套协议" icon="document">Protobuf 定义所有消息，手机是服务端，PC 用 Python、C++ 或浏览器接入。</Card>
  <Card title="可录可放" icon="open-book">录成 MCAP，消息格式与协议相同，可以在 Rerun 里回放。</Card>
  <Card title="远程配置" icon="setting">参数自描述，可以从 PC、手机界面、YAML 预设或 MCP 工具修改。</Card>
</CardGrid>
`;
const enHome = zhHome
  .replace(`title: ${JSON.stringify(HOME.zh.title)}`, `title: ${JSON.stringify(HOME.en.title)}`)
  .replace(`description: ${JSON.stringify(HOME.zh.description)}`, `description: ${JSON.stringify(HOME.en.description)}`)
  .replace(homeJsonLd(""), homeJsonLd("en/"))
  .replace("tagline: 把手机变成机器人的感知终端：相机、IMU、ARKit / ARCore 位姿、LiDAR 深度，Protobuf 协议，Python / Web / C++ 接收。", "tagline: Turn your phone into a perception device for robots. Camera, IMU, ARKit / ARCore pose, LiDAR depth, a Protobuf protocol, received from Python, a browser or C++.")
  .replace("text: 开始使用\n      link: /start/overview/", "text: Get started\n      link: /en/start/overview/")
  .replace("link: /python/install/", "link: /en/python/install/")
  .replace("## 三种接收方式", "## Three ways to receive")
  .replace('title="Python 包" description="pip install imuninn：脚本、数据集、Rerun、MCAP、MCP。" href="/python/quickstart/"', 'title="Python package" description="pip install imuninn: scripts, datasets, Rerun, MCAP, MCP." href="/en/python/quickstart/"')
  .replace('title="Web 查看器" description="在浏览器里打开，不用安装。" href="/web/web-viewer/"', 'title="Web viewer" description="Open it in a browser, nothing to install." href="/web/web-viewer/"')
  .replace('title="C++ 库" description="无依赖，实时控制程序直接链接。" href="/cpp/cpp-client/"', 'title="C++ library" description="Dependency-free, links straight into real-time programs." href="/cpp/cpp-client/"')
  .replace('<Card title="低延迟" icon="rocket">USB 直连：IMU 2.6 ms、位姿 39 ms、视频 49 ms；60 Hz 位姿 / 100 Hz IMU / 60 fps H.264 / 60 Hz 深度同时零丢包。</Card>', '<Card title="Low latency" icon="rocket">Over USB: IMU 2.6 ms, pose 39 ms, video 49 ms; 60 Hz pose, 100 Hz IMU, 60 fps H.264 and 60 Hz depth at once with no drops.</Card>')
  .replace('<Card title="一套协议" icon="document">Protobuf 定义所有消息，手机是服务端，PC 用 Python、C++ 或浏览器接入。</Card>', '<Card title="One protocol" icon="document">Protobuf defines every message; the phone is the server, receive from Python, C++ or a browser.</Card>')
  .replace('<Card title="可录可放" icon="open-book">录成 MCAP，消息格式与协议相同，可以在 Rerun 里回放。</Card>', '<Card title="Record and replay" icon="open-book">Recorded to MCAP in the same message format as the protocol, and replayed in Rerun.</Card>')
  .replace('<Card title="远程配置" icon="setting">参数自描述，可以从 PC、手机界面、YAML 预设或 MCP 工具修改。</Card>', '<Card title="Remote configuration" icon="setting">Self-describing parameters, changed from the PC, the phone UI, YAML profiles or MCP tools.</Card>');
// "What people use it for": links to the guide pages, only when that section exists in this build.
const guide = (slug) => emitted.has(`/guides/${slug}/`);
const useCases = (en) => {
  const p = en ? "/en" : "";
  const cards = [
    ["iphone-lidar-python", "iPhone LiDAR 深度传到 Python", "Stream iPhone LiDAR depth to Python", "256×192 深度图、置信度和内参，NumPy 数组。", "256×192 depth, confidence and intrinsics as NumPy arrays."],
    ["phone-imu-camera", "手机当 IMU 和相机", "A phone as IMU and camera", "100 到 400 Hz 的 IMU 和 H.264 视频，镜头和曝光可远程控制。", "IMU at 100 to 400 Hz and H.264 video, with remote lens and exposure control."],
    ["arkit-pose-teleop", "用手机做遥操作", "Phone teleoperation", "ARKit / ARCore 6DoF 位姿，60 Hz，作为机械臂的控制输入。", "ARKit / ARCore 6-DoF pose at 60 Hz as a robot-arm controller."],
    ["dataset-mcap", "采集视觉惯性数据集", "Record a visual-inertial dataset", "视频、IMU、位姿、深度录成一个 MCAP 文件。", "Video, IMU, pose and depth in one MCAP file."],
    ["ros2", "在 ROS 2 里使用", "Use it in ROS 2", "imuninn_ros 包：话题、TF 和参数，C++ 与 Python 节点。", "The imuninn_ros package: topics, TF and parameters, C++ and Python nodes."],
  ].filter((c) => guide(c[0]));
  if (!cards.length) return "";
  const compare = emitted.has("/start/alternatives/")
    ? (en ? `\nComparing options? See [how iMuninn compares with Record3D, ROS 2 sensor apps and sensor loggers](${p}/start/alternatives/).\n`
          : `\n在比较方案？见 [iMuninn 与 Record3D、ROS 2 传感器 App、传感器记录类 App 的对比](${p}/start/alternatives/)。\n`)
    : "";
  return `\n## ${en ? "What people use it for" : "常见用途"}\n\n<CardGrid>\n`
    + cards.map((c) => `  <LinkCard title="${en ? c[2] : c[1]}" description="${en ? c[4] : c[3]}" href="${p}/guides/${c[0]}/" />`).join("\n")
    + `\n</CardGrid>\n${compare}`;
};
writeFileSync(join(out, "index.mdx"), zhHome + useCases(false));
mkdirSync(join(out, "en"), { recursive: true });
writeFileSync(join(out, "en/index.mdx"), enHome + useCases(true));

// 404: Starlight builds only one dist/404.html (root locale), and Cloudflare Pages serves it for
// every missing path, /en/ included, so the page carries both languages.
writeFileSync(join(out, "404.md"), `---
title: 页面未找到 · Page not found
template: splash
editUrl: false
pagefind: false
hero:
  title: "404"
  tagline: 这个页面不存在，可能已经移动或改名。<br />This page doesn't exist. It may have moved or been renamed.
  actions:
    - text: 返回首页
      link: /
      icon: right-arrow
    - text: English home
      link: /en/
      variant: minimal
    - text: Web 查看器 · Web viewer
      link: https://imuninn-webviewer.projects.weijinqi.com/
      variant: minimal
      icon: external
---

可以用顶部的搜索找一找，或者从[项目概览](/start/overview/)读起。

Try the search at the top, or start from the [overview](/en/start/overview/).
`);

// llms.txt (https://llmstxt.org) and llms-full.txt for AI crawlers and agents. Only pages that
// have a description and exist in this build are listed, so private sections never leak in.
const pageFile = (slug, locale) => join(out, locale, `${slug}.md`);
const listed = Object.keys(DESCRIPTIONS).filter((slug) => existsSync(pageFile(slug, "")));
const urlOf = (slug, locale) => `${SITE}/${locale}${slug}/`;
const titleOf = (slug, locale) => {
  const f = existsSync(pageFile(slug, locale)) ? pageFile(slug, locale) : pageFile(slug, "");
  return (readFileSync(f, "utf8").match(/^title: "?(.*?)"?$/m) || [])[1] || slug;
};
// The iPhone dimensions pages (src/pages/iphone-dimensions/) are not docs pages; list them too.
const IPHONE_MODELS = JSON.parse(readFileSync(resolve(here, "../../protocol/frames/iphone-frames.json"), "utf8")).models;
const IPHONE_KEYS = Object.keys(IPHONE_MODELS).sort();
const llms = [
  "# iMuninn",
  "",
  "> iMuninn turns your phone (iPhone or Android) into a perception device for robots: H.264 camera, IMU, ARKit / ARCore 6-DoF pose with per-frame intrinsics, LiDAR and front TrueDepth depth (ARCore depth on Android), GPS, barometer and microphone audio, streamed over Wi-Fi or USB with a Protobuf protocol. The phone is the server; receivers are a Python package (`pip install imuninn`), a web viewer and a C++ library. Free and open source (MIT / Apache-2.0). On a robot, one phone serves as a complete sensor stack (robot sensor, networked sensor) in one device on one clock. Typical uses: streaming iPhone LiDAR depth to Python, using a phone as an IMU or camera for a robot, phone teleoperation with ARKit pose, and recording visual-inertial datasets to MCAP.",
  "",
  `Source: https://github.com/Bardreamaster/imuninn. Python package: https://pypi.org/project/imuninn/. Web viewer: https://imuninn-webviewer.projects.weijinqi.com. Full text of these docs: ${SITE}/llms-full.txt`,
  "",
  "## Docs (English)",
  "",
  ...listed.map((slug) => `- [${titleOf(slug, "en/")}](${urlOf(slug, "en/")}): ${DESCRIPTIONS[slug].en}${existsSync(pageFile(slug, "en/")) ? "" : " (Chinese only)"}`),
  "",
  "## iPhone dimensions",
  "",
  `- [iPhone dimensions & camera positions](${SITE}/en/iphone-dimensions/): body size, camera bump height and the positions of every camera, the flash, LiDAR and MagSafe for ${IPHONE_KEYS.length} iPhone models (iPhone 12 to 18 Pro, Air, 16e, 17e, SE, Duo), from Apple's dimensional drawings, with a 3D view and glb / URDF / MJCF downloads. One page per model: ${SITE}/en/iphone-dimensions/<model>/ (for example ${SITE}/en/iphone-dimensions/iphone-17-pro/). Chinese: ${SITE}/iphone-dimensions/. Raw data: ${SITE}/parameter-definition/iphone-frames.json`,
  ...IPHONE_KEYS.map((k) => `  - [${IPHONE_MODELS[k].name}](${SITE}/en/iphone-dimensions/${k}/)`),
  "",
  "## 文档（中文）",
  "",
  ...listed.map((slug) => `- [${titleOf(slug, "")}](${urlOf(slug, "")}): ${DESCRIPTIONS[slug].zh}`),
  "",
];
writeFileSync(resolve(here, "../public/llms.txt"), llms.join("\n"));
const full = [llms.slice(0, 5).join("\n")];
for (const slug of listed) {
  const locale = existsSync(pageFile(slug, "en/")) ? "en/" : "";
  const md = readFileSync(pageFile(slug, locale), "utf8");
  const title = titleOf(slug, locale);
  const body = md.replace(/^---\n[\s\S]*?\n---\n/, "").trim();
  full.push(`# ${title}\n\nURL: ${urlOf(slug, locale)}\n\n${body}`);
}
writeFileSync(resolve(here, "../public/llms-full.txt"), full.join("\n\n---\n\n") + "\n");

console.log(`synced ${n} docs -> ${out}`);
