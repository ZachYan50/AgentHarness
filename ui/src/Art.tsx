import { memo } from "react"
import mark from "../../docs/A-Star/AgentHarness.svg?inline"

export function Logo({ size = 32 }: { size?: number }) {
  return (
    <img
      src={mark}
      width={size}
      height={size}
      alt=""
      aria-hidden
      draggable={false}
      style={{ flexShrink: 0 }}
    />
  )
}

function landscape() {
  let seed = 5021
  const rnd = () => (seed = (Math.imul(1664525, seed) + 1013904223) >>> 0) / 4294967296
  function coast(points: number[][], shear: number) {
    let trail: number[][] = []
    function split(a: number[], b: number[], n: number) {
      if (b[0] - a[0] < 1.5) {
        trail.push(a)
        return
      }
      const mid = [(a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5 + (rnd() - 0.5) * n]
      split(a, mid, n * 0.61)
      split(mid, b, n * 0.57)
    }
    points.slice(1).forEach((b, i) => split(points[i], b, shear))
    trail.push(points.at(-1)!)
    return trail
  }
  const ridges = [
    [
      [0, 141],
      [91, 123],
      [155, 85],
      [173, 91],
      [207, 67],
      [230, 83],
      [258, 65],
      [277, 72],
      [323, 42],
      [339, 56],
      [349, 51],
      [387, 85],
      [411, 65],
      [449, 96],
      [500, 108],
    ],
    [
      [0, 147],
      [105, 128],
      [153, 109],
      [184, 113],
      [237, 80],
      [255, 93],
      [284, 79],
      [326, 111],
      [350, 104],
      [384, 88],
      [426, 100],
      [468, 79],
      [500, 104],
    ],
    [
      [0, 154],
      [95, 136],
      [148, 113],
      [184, 121],
      [238, 111],
      [270, 126],
      [302, 120],
      [356, 98],
      [410, 118],
      [500, 91],
    ],
    [
      [0, 166],
      [60, 148],
      [130, 137],
      [170, 128],
      [190, 126],
      [242, 144],
      [285, 154],
      [339, 146],
      [370, 127],
      [414, 118],
      [448, 129],
      [500, 136],
    ],
    [
      [0, 166],
      [92, 164],
      [145, 154],
      [205, 149],
      [239, 155],
      [310, 166],
      [338, 159],
      [367, 148],
      [412, 142],
      [472, 114],
      [500, 138],
    ],
  ]
  function fir(x: number, y: number, h: number, shade: string) {
    let p = "M0 0"
    for (let k = 1; k <= 9; k++)
      p +=
        " L" + (-k * (0.8 + rnd() * 0.7)).toFixed(1) + " " + (k * 5.6 + 4) + " L" + -k * 0.44 + " " + k * 5.6
    p += " L-1 61 L1 61"
    for (let k = 9; k >= 1; k--)
      p +=
        " L" +
        (k * (0.8 + rnd() * 0.72)).toFixed(1) +
        " " +
        (k * 5.6 + 4) +
        " L" +
        k * 0.45 +
        " " +
        (k * 5.6 - 4)
    return (
      <path
        key={x}
        d={p + "Z"}
        fill={shade}
        transform={"translate(" + x + " " + (y - h) + ") scale(" + h / 60 + ")"}
      />
    )
  }
  const colors = ["#d3ded6", "#9fbfb4", "#68988a", "#387267", "#1d554e"]
  return (
    <svg className="land" viewBox="0 0 500 174" fill="none" aria-hidden>
      <defs>
        <linearGradient id="veil">
          <stop stopColor="white" stopOpacity="0" />
          <stop offset=".31" stopColor="white" />
          <stop offset=".82" stopColor="white" />
          <stop offset="1" stopColor="white" stopOpacity="0" />
        </linearGradient>
        <mask id="mountains">
          <path d="M0 0H500V174H0Z" fill="url(#veil)" />
        </mask>
        <linearGradient id="mist" x2="0" y2="1">
          <stop stopColor="var(--bg)" stopOpacity="0" />
          <stop offset="1" stopColor="var(--bg)" stopOpacity=".7" />
        </linearGradient>
        <linearGradient id="sun" x2="0" y2="1">
          <stop stopColor="#e99c64" />
          <stop offset="1" stopColor="#f5ce92" />
        </linearGradient>
        <filter id="grain" x="0" y="0" width="100%" height="100%">
          <feTurbulence baseFrequency=".74" type="fractalNoise" numOctaves="3" stitchTiles="stitch" />
        </filter>
        <clipPath id="disk">
          <circle cx="261" cy="61" r="35" />
        </clipPath>
      </defs>
      <g mask="url(#mountains)">
        <circle cx="261" cy="61" r="35" fill="url(#sun)" />
        <g clipPath="url(#disk)" opacity=".5">
          {[53, 58, 62, 65, 71, 76].map((y) => (
            <path key={y} d={"M205 " + y + "h" + (36 + rnd() * 41)} stroke="var(--bg)" />
          ))}
        </g>
        {ridges.map((points, i) => {
          const trail = coast(points, [12, 11, 8, 5, 4][i])
          const path = "M" + trail.map(([x, y]) => x.toFixed(1) + " " + y.toFixed(1)).join("L") + "V178H0Z"
          return (
            <g key={i}>
              <path d={path} fill={colors[i]} />
              {i === 0 && (
                <path
                  d="M288 68 323 42 339 56 349 51 373 73 349 58 351 66 330 54 321 51 313 62 316 51Z"
                  fill="var(--bg)"
                  opacity=".65"
                />
              )}
              {i >= 2 &&
                trail
                  .filter((_, j) => j % (i === 4 ? 3 : 2) === 0)
                  .map(([x, y]) =>
                    fir(x, y + 2, 2 + rnd() ** 2 * [0, 0, 6, 13, 26][i] * (x > 310 ? 1.25 : 0.76), colors[i]),
                  )}
              {i < 4 && <path d={path} fill="url(#mist)" />}
            </g>
          )
        })}
        {[
          [376, 154, 48],
          [397, 148, 67],
          [424, 142, 49],
          [410, 150, 35],
          [142, 161, 33],
          [130, 162, 20],
        ].map(([x, y, h]) => fir(x, y, h, colors[4]))}
        <path d="M0 0H500V174H0Z" filter="url(#grain)" opacity=".092" style={{ mixBlendMode: "multiply" }} />
      </g>
      {[
        [143, 53, 1.2],
        [165, 42, 0.8],
        [180, 57, 0.65],
        [373, 33, 0.8],
        [390, 26, 0.55],
      ].map(([x, y, s]) => (
        <path
          key={x}
          transform={"translate(" + x + " " + y + ") scale(" + s + ")"}
          d="M-6 -2Q-2 -2 0 1Q3 -3 7 -4"
          stroke="var(--muted)"
          strokeWidth="1.3"
          strokeLinecap="round"
        />
      ))}
    </svg>
  )
}
export const Landscape = memo(landscape)
