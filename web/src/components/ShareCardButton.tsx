import { useEffect, useState } from "react";
import { Download, LoaderCircle } from "lucide-react";
import { C, cx } from "./ui";

export interface ShareCardStat {
  label: string;
  value: string | number;
}

export interface ShareCardButtonProps {
  title: string;
  eyebrow?: string;
  verdict?: string;
  heroStat?: string | number;
  heroLabel?: string;
  subStats?: readonly ShareCardStat[];
  footer?: string;
  filename?: string;
}

const WIDTH = 1200;
const HEIGHT = 630;
const SERIF = "Georgia, serif";
const MONO = "Consolas, monospace";
const SANS = "Arial, sans-serif";

function escapeSvg(text: string) {
  return text.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, "").replace(/[&<>"']/g, character => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;" }[character] ?? character
  ));
}

function textLines(ctx: CanvasRenderingContext2D, text: string, width: number, limit: number) {
  const lines: string[] = [];
  let remaining = text.trim().replace(/\s+/g, " ");
  for (let index = 0; index < limit && remaining; index++) {
    if (ctx.measureText(remaining).width <= width) {
      lines.push(remaining);
      break;
    }

    const last = index === limit - 1;
    const characters = Array.from(remaining);
    let low = 1;
    let high = characters.length;
    const suffix = last ? "…" : "";
    while (low < high) {
      const middle = Math.ceil((low + high) / 2);
      if (ctx.measureText(characters.slice(0, middle).join("") + suffix).width <= width) low = middle;
      else high = middle - 1;
    }
    const fit = characters.slice(0, low).join("");
    const space = fit.lastIndexOf(" ");
    const line = space > 0 ? fit.slice(0, space) : fit;
    lines.push(line + suffix);
    remaining = remaining.slice(line.length).trimStart();
  }
  return lines;
}

function cardSvg(ctx: CanvasRenderingContext2D, props: ShareCardButtonProps, url: string) {
  const { title, eyebrow = "Scorebook", verdict, heroStat, heroLabel, subStats = [], footer = "Cricsheet IPL ball-by-ball data" } = props;
  const mint = C.mint;
  const hasHero = heroStat != null || Boolean(heroLabel);
  const hasMetrics = hasHero || subStats.length > 0;

  function line(value: string | number, x: number, y: number, width: number, size: number, family: string, fill: string, weight = 400, limit = 1, lineGap = size * 1.12) {
    ctx.font = `${weight} ${size}px ${family}`;
    return textLines(ctx, String(value), width, limit).map((part, index) =>
      `<text x="${x}" y="${y + index * lineGap}" fill="${fill}" font-family="${family}" font-size="${size}" font-weight="${weight}">${escapeSvg(part)}</text>`,
    ).join("");
  }

  const statsX = hasHero ? 432 : 64;
  const statsWidth = 1136 - statsX;
  const twoRows = subStats.length > (hasHero ? 3 : 4);
  const columns = Math.max(1, Math.ceil(subStats.length / (twoRows ? 2 : 1)));
  const cellWidth = statsWidth / columns;
  const stats = subStats.map(({ label, value }, index) => {
    const x = statsX + (index % columns) * cellWidth;
    const y = 381 + Math.floor(index / columns) * 75;
    const valueSize = Math.min(twoRows ? 29 : 40, cellWidth / 4);
    return `<path d="M${x} ${y - 12}v59" stroke="${C.turfLight}" opacity=".48"/>`
      + line(label, x + 15, y, cellWidth - 25, 15, SANS, C.grid, 700)
      + line(value, x + 15, y + 37, cellWidth - 25, valueSize, MONO, C.chalk, 700);
  }).join("");

  return `<svg xmlns="http://www.w3.org/2000/svg" width="${WIDTH}" height="${HEIGHT}" viewBox="0 0 ${WIDTH} ${HEIGHT}">
    <title>${escapeSvg(title)}</title>
    <desc>${escapeSvg(url)}</desc>
    <defs>
      <linearGradient id="masthead" x1="0%" x2="100%"><stop stop-color="${C.nightSoft}"/><stop offset="1" stop-color="${C.turfStrong}"/></linearGradient>
    </defs>
    <rect width="1200" height="630" fill="${C.night}"/>
    <path d="M0 0h1200v99H0z" fill="url(#masthead)"/>
    <path d="M0 99h1200" stroke="${mint}" stroke-width="3"/>
    <path d="M65 34v33m9-33v33m9-33v33" stroke="${mint}" stroke-width="4" stroke-linecap="round"/>
    ${line("CreaseCheck", 104, 65, 420, 37, SANS, C.chalk, 700)}
    ${line(eyebrow.toUpperCase(), 830, 62, 306, 18, MONO, C.chalk, 700)}
    ${line(title, 64, 174, 1072, 58, SERIF, C.chalk, 700, 2, 62)}
    ${verdict ? line(verdict, 65, 283, 1069, 24, SANS, C.grid, 400, 2, 29) : ""}
    ${hasMetrics ? `<path d="M64 339h1072" stroke="${C.turfLight}" opacity=".48"/>` : ""}
    ${heroLabel ? line(heroLabel.toUpperCase(), 65, 380, 335, 17, MONO, mint, 700) : ""}
    ${heroStat != null ? line(heroStat, 64, 461, subStats.length ? 350 : 1072, 70, MONO, mint, 700) : ""}
    ${stats}
    <path d="M64 533h1072" stroke="${C.turfLight}" opacity=".48"/>
    ${line(footer, 64, 561, 1072, 17, SANS, C.chalk, 700)}
    ${line(url, 64, 584, 1072, 14, MONO, C.grid, 400, 2, 18)}
  </svg>`;
}

async function downloadCard(props: ShareCardButtonProps) {
  const canvas = document.createElement("canvas");
  canvas.width = WIDTH;
  canvas.height = HEIGHT;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Canvas unavailable");

  const permalink = window.location.hash ? window.location.href : new URL("#/", window.location.href).href;
  const svg = new Blob([cardSvg(ctx, props, permalink)], { type: "image/svg+xml;charset=utf-8" });
  const imageUrl = URL.createObjectURL(svg);
  try {
    const image = new Image();
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve();
      image.onerror = () => reject(new Error("Could not render the share card"));
      image.src = imageUrl;
    });
    ctx.drawImage(image, 0, 0, WIDTH, HEIGHT);
  } finally {
    URL.revokeObjectURL(imageUrl);
  }

  const png = await new Promise<Blob>((resolve, reject) =>
    canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error("Could not encode the share card")), "image/png"),
  );
  const downloadUrl = URL.createObjectURL(png);
  const link = document.createElement("a");
  const name = props.filename?.replace(/\.(png|svg)$/i, "").replace(/[<>:"/\\|?*\u0000-\u001f]/g, "-").trim();
  link.href = downloadUrl;
  link.download = `${name || "creasecheck-scorebook"}.png`;
  document.body.append(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(downloadUrl), 1000);
  }
}

export function ShareCardButton(props: ShareCardButtonProps) {
  const [state, setState] = useState<"idle" | "saving" | "saved" | "error">("idle");

  useEffect(() => {
    if (state !== "saved" && state !== "error") return;
    const timer = window.setTimeout(() => setState("idle"), 3200);
    return () => window.clearTimeout(timer);
  }, [state]);

  async function save() {
    setState("saving");
    try {
      await downloadCard(props);
      setState("saved");
    } catch {
      setState("error");
    }
  }

  const feedback = state === "saved" ? "Saved PNG" : state === "error" ? "Could not save PNG" : "";
  return (
    <span className="relative inline-flex">
      <button type="button" className="cc-action" onClick={() => { void save(); }} disabled={state === "saving"}>
        {state === "saving" ? <LoaderCircle size={15} aria-hidden="true" className="animate-spin motion-reduce:animate-none" /> : <Download size={15} aria-hidden="true" />}
        {state === "saving" ? "Saving PNG…" : "Share card"}
      </button>
      <span role="status" className={cx("pointer-events-none absolute right-0 top-full z-10 mt-1.5 whitespace-nowrap rounded-md border px-2.5 py-1 text-xs font-semibold shadow-sm", !feedback && "sr-only", state === "error" ? "border-down/25 bg-down-soft text-down" : "border-hair bg-night text-chalk")}>
        {feedback}
      </span>
    </span>
  );
}
