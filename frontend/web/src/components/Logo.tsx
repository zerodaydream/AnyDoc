import { useId } from 'react'

/** EveryDoc brand marks, drawn from the owner's artwork (everydoc-ai.svg). Motion lives in index.css (.ad-mark). */

export type MarkState = 'idle' | 'thinking' | 'streaming'

/** Sizes are given in px at a 16 px root and drawn in rem, so the logo grows with the fluid UI scale. */
const rem = (px: number) => `${px / 16}rem`

/**
 * The mark: a clay page with a fold, and a lens holding a check (the answer, verified against the file).
 * `state` drives motion: thinking = the lens scans the page, streaming = a light sweeps the page, idle = still.
 * `enter` assembles the mark once on mount; a live answer that finishes stamps the check. `halo` = background behind.
 */
export function LogoMark({
  size = 24,
  state = 'idle',
  enter = false,
  halo = 'var(--bg)',
  className = '',
}: {
  size?: number
  state?: MarkState
  enter?: boolean
  halo?: string
  className?: string
}) {
  const id = useId().replace(/:/g, '')
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={rem(size)}
      height={rem(size)}
      viewBox="52 37 240 240"
      fill="none"
      aria-hidden
      data-state={state}
      data-enter={enter || undefined}
      className={`ad-mark shrink-0 ${className}`}
    >
      <defs>
        <linearGradient id={`${id}p`} x1="68" y1="65" x2="215" y2="260" gradientUnits="userSpaceOnUse">
          <stop stopColor="#F1844B" />
          <stop offset="1" stopColor="#C9572F" />
        </linearGradient>
        <linearGradient id={`${id}f`} x1="175" y1="77" x2="225" y2="145" gradientUnits="userSpaceOnUse">
          <stop stopColor="#FFA064" />
          <stop offset="1" stopColor="#E87942" />
        </linearGradient>
        <linearGradient id={`${id}s`} x1="76" y1="160" x2="198" y2="242" gradientUnits="userSpaceOnUse">
          <stop stopColor="#78301F" />
          <stop offset="1" stopColor="#A74627" />
        </linearGradient>
        <linearGradient id={`${id}g`} x1="0" y1="0" x2="1" y2="0">
          <stop stopColor="#FFF" stopOpacity="0" />
          <stop offset="0.5" stopColor="#FFF" stopOpacity="0.55" />
          <stop offset="1" stopColor="#FFF" stopOpacity="0" />
        </linearGradient>
        <clipPath id={`${id}c`}>
          <path d="M80 96C80 84 88 74 99 70L178 40C189 36 201 39 210 48L250 89C257 96 261 106 261 115V205C261 219 249 231 235 231H106C92 231 80 219 80 205V96Z" />
        </clipPath>
      </defs>
      <g className="ad-mark-doc">
        <path d="M80 96C80 84 88 74 99 70L178 40C189 36 201 39 210 48L250 89C257 96 261 106 261 115V205C261 219 249 231 235 231H106C92 231 80 219 80 205V96Z" fill={`url(#${id}p)`} />
        <g className="ad-mark-shade">
          <path d="M80 144L179 108C190 104 202 112 202 124V150L108 185C94 190 80 180 80 165V144Z" fill="#742F20" />
          <path d="M80 165L108 185L135 201C146 208 147 224 135 232L119 244C109 251 96 248 88 239C83 233 80 226 80 218V165Z" fill="#A84728" />
          <path d="M135 201L202 175V205C202 219 190 231 176 231H119L135 232C147 224 146 208 135 201Z" fill={`url(#${id}s)`} />
        </g>
        <g clipPath={`url(#${id}c)`}>
          <rect className="ad-mark-glint" x="20" y="20" width="70" height="240" fill={`url(#${id}g)`} transform="skewX(-18)" />
        </g>
        <path className="ad-mark-fold" d="M178 40C189 36 201 39 210 48L250 89C257 96 261 106 261 115H205C190 115 178 103 178 88V40Z" fill={`url(#${id}f)`} />
      </g>
      <g className="ad-mark-lens">
        <path className="ad-mark-handle" pathLength={1} d="M218 224L259 265" stroke="var(--logo-lens)" strokeWidth="20" strokeLinecap="round" />
        <circle cx="193" cy="199" r="52" fill={halo} />
        <circle cx="193" cy="199" r="40" fill="var(--logo-lens)" />
        <path className="ad-mark-check" pathLength={1} d="M175 199L188 212L213 185" stroke="#F1844B" strokeWidth="11" strokeLinecap="round" strokeLinejoin="round" />
      </g>
    </svg>
  )
}

// "EveryDoc" (Outfit Light 300) and "AI" (Outfit Medium 500) as outlines: no font download, same on every device.
// Outfit is SIL OFL 1.1; outlines made once with fontTools + HarfBuzz from @fontsource/outfit 5.3.0.
const NAME = 'M88 0V-688H535V-621H161V-385H509V-320H161V-67H541V0ZM804.0 0 587.0 -470H665.0L826.0 -108L988.0 -470H1064.0L845.0 0ZM1329.0 10Q1258.0 10 1202.0 -22.0Q1146.0 -54 1113.5 -110.0Q1081.0 -166 1081.0 -236Q1081.0 -305 1113.0 -360.5Q1145.0 -416 1200.0 -448.0Q1255.0 -480 1323.0 -480Q1387.0 -480 1436.5 -451.0Q1486.0 -422 1514.5 -370.5Q1543.0 -319 1543.0 -252Q1543.0 -244 1542.0 -233.5Q1541.0 -223 1538.0 -209H1153.0Q1157.0 -173 1174.0 -143Q1196.0 -102 1236.5 -79.0Q1277.0 -56 1330.0 -56Q1373.0 -56 1409.0 -71.5Q1445.0 -87 1470.0 -118L1515.0 -72Q1482.0 -33 1433.5 -11.5Q1385.0 10 1329.0 10ZM1153.0 -269H1475.0Q1472.0 -307 1458.0 -337Q1439.0 -374 1404.5 -394.5Q1370.0 -415 1321.0 -415Q1270.0 -415 1232.0 -393.0Q1194.0 -371 1173.0 -332Q1157.0 -304 1153.0 -269ZM1630.0 0V-470H1700.0V-408Q1707.0 -418 1715.0 -428Q1758.0 -480 1834.0 -480Q1869.0 -480 1898.0 -467.5Q1927.0 -455 1952.0 -428L1906.0 -379Q1889.0 -398 1868.5 -406.0Q1848.0 -414 1822.0 -414Q1768.0 -414 1734.0 -378.5Q1700.0 -343 1700.0 -274V0ZM2025.0 198 2137.0 -34 1947.0 -470H2024.0L2176.0 -110L2336.0 -470H2414.0L2193.0 2L2102.0 198ZM2503.0 0V-688H2752.0Q2827.0 -688 2890.5 -662.5Q2954.0 -637 3001.5 -590.5Q3049.0 -544 3075.0 -481.5Q3101.0 -419 3101.0 -344Q3101.0 -271 3075.0 -208.0Q3049.0 -145 3002.0 -98.5Q2955.0 -52 2891.5 -26.0Q2828.0 0 2754.0 0ZM2576.0 -621V-68H2750.0Q2831.0 -68 2893.0 -103.5Q2955.0 -139 2990.0 -201.5Q3025.0 -264 3025.0 -345.0Q3025.0 -426 2990.0 -488.0Q2955.0 -550 2893.0 -585.5Q2831.0 -621 2750.0 -621ZM3418.0 10Q3350.0 10 3294.5 -23.0Q3239.0 -56 3206.5 -112.0Q3174.0 -168 3174.0 -237Q3174.0 -305 3206.5 -360.0Q3239.0 -415 3294.5 -447.5Q3350.0 -480 3418.0 -480Q3487.0 -480 3542.0 -448.0Q3597.0 -416 3629.5 -360.5Q3662.0 -305 3662.0 -237Q3662.0 -167 3629.5 -111.5Q3597.0 -56 3542.0 -23.0Q3487.0 10 3418.0 10ZM3418.0 -58Q3468.0 -58 3506.5 -81.0Q3545.0 -104 3567.5 -145.0Q3590.0 -186 3590.0 -237Q3590.0 -288 3567.5 -327.5Q3545.0 -367 3506.5 -390.0Q3468.0 -413 3418.0 -413Q3369.0 -413 3330.0 -390.0Q3291.0 -367 3269.0 -327.5Q3247.0 -288 3247.0 -237Q3247.0 -185 3269.0 -144.5Q3291.0 -104 3330.0 -81.0Q3369.0 -58 3418.0 -58ZM3967.0 10Q3898.0 10 3842.5 -22.5Q3787.0 -55 3754.5 -111.0Q3722.0 -167 3722.0 -236Q3722.0 -305 3754.5 -360.5Q3787.0 -416 3842.5 -448.0Q3898.0 -480 3967.0 -480Q4020.0 -480 4066.0 -460.0Q4112.0 -440 4144.0 -404L4098.0 -357Q4074.0 -384 4040.0 -398.5Q4006.0 -413 3967.0 -413Q3917.0 -413 3878.0 -390.0Q3839.0 -367 3817.0 -327.5Q3795.0 -288 3795.0 -236Q3795.0 -185 3817.0 -144.5Q3839.0 -104 3878.0 -81.0Q3917.0 -58 3967.0 -58Q4007.0 -58 4041.0 -72.5Q4075.0 -87 4099.0 -114L4146.0 -67Q4113.0 -30 4066.5 -10.0Q4020.0 10 3967.0 10Z'
const AI = 'M24 0 312 -700H392L678 0H554L501 -135H200L146 0ZM461 -235 351 -514 240 -235ZM850.0 0V-700H965.0V0Z'

/** Lockup: mark, "EveryDoc" in Outfit Light, and a small clay "AI" beside it. `halo` = the bar's background. */
export function Wordmark({ height = 30, halo }: { height?: number; halo?: string }) {
  const cap = height * 0.46 // cap height of the name, in px
  const desc = (cap * 198) / 688 // the "y" descender below the baseline
  return (
    <span role="img" aria-label="EveryDoc AI" className="inline-flex shrink-0 select-none items-center" style={{ gap: rem(height * 0.3) }}>
      <LogoMark size={height} halo={halo} />
      <svg
        xmlns="http://www.w3.org/2000/svg"
        viewBox="88 -688 4547 886"
        height={rem(cap + desc)}
        width={rem(((cap + desc) * 4547) / 886)}
        aria-hidden
        style={{ marginTop: rem(desc) }}
        className="shrink-0"
      >
        <path d={NAME} fill="var(--text)" />
        <path d={AI} fill="var(--logo-ai)" transform="translate(4236 -399) scale(0.413)" />
      </svg>
    </span>
  )
}
