import { useId } from "react";

export function Trail({
  scene = "trail",
}: {
  scene?: "trail" | "lookout" | "lake";
}) {
  const id = useId();
  return (
    <svg className="trail" viewBox="0 0 540 200" fill="none" aria-hidden="true">
      <defs>
        <linearGradient id={`${id}-fade`}>
          <stop stopColor="white" stopOpacity="0" />
          <stop offset=".34" stopColor="white" />
        </linearGradient>
        <mask id={`${id}-mist`}>
          <path fill={`url(#${id}-fade)`} d="M0 0h540v200H0z" />
        </mask>
        <path
          id={`${id}-pine`}
          d="M0 2L-3-2V-13L-17-10 -8-27 -14-24 -6-41 -11-39 0-65 11-39 6-41 14-24 8-27 17-10 3-13V-2Z"
        />
      </defs>
      <g mask={`url(#${id}-mist)`}>
        <circle
          cx="360"
          cy={scene === "lake" ? 103 : 88}
          r="53"
          fill="#f5c568"
        />
        <path
          d="M120 83h115q-4-9-19-9-18-28-42-9-24-7-29 10-20 0-25 8M390 60h116q-10-9-27-8-7-18-27-10-25-17-32 9-24 0-30 9"
          fill="#fff"
          opacity=".78"
        />
        <path
          d="M0 151L85 111 119 120 202 79 249 104 289 74 343 116 473 79 540 97V200H0"
          fill="#b6d4bf"
        />
        <path
          d="M0 161L122 108 200 136 250 121 335 84 375 111 429 93 540 141V200H0"
          fill="#88b49c"
        />
        <path d="M0 158Q106 113 200 143T400 132L540 106V200H0" fill="#548f79" />
        <path
          d="M55 200Q143 164 222 166C311 168 319 106 407 102Q471 93 540 119V200"
          fill="#89b862"
        />
        <path
          d="M0 200Q79 157 205 175T365 161Q454 127 540 153V200"
          fill="#386e58"
        />
        {scene === "lake" ? (
          <g>
            <path fill="#84c7bc" d="M120 130H540V200H120Z" />
            <path
              fill="#f9e3a2"
              d="M315 130h90l-25 5h-45zm14 11h63l-11 4h-43zm17 11h29l7 4h-43zm-17 12h56l-21 5h-26z"
            />
            <path
              stroke="#d6f1df"
              strokeWidth="3"
              strokeLinecap="round"
              d="M231 139h43m124 10h25m-143 22h39m68 6h30"
            />
            <path fill="#fff7dc" d="M292 99v50h-32zm5 13 19 37h-19z" />
            <path fill="#bc502b" d="M252 152h70l-11 10h-48z" />
          </g>
        ) : scene === "lookout" ? (
          <g>
            <path
              stroke="#204d41"
              strokeWidth="5"
              d="M385 74l-7 45m37-45 7 34m-40-26 39 25m-4-25-38 35M366 76h68"
            />
            <path
              fill="#ffe3a1"
              stroke="#204d41"
              strokeWidth="4"
              d="M378 49h44v25h-44zM393 49v25m14 0V49"
            />
            <path fill="#dd6c3b" d="M366 49l34-22 34 22z" />
            <path stroke="#204d41" strokeWidth="3" d="M369 76V63h62v13" />
          </g>
        ) : (
          <>
            <path
              d="M397 103C333 114 444 125 365 139S251 174 353 200H418C297 176 323 159 383 143S358 116 397 103"
              fill="#f4e4ac"
            />
            <path d="M404 103V47" stroke="#204d41" strokeWidth="3" />
            <path
              d="M405 47Q417 41 427 47T451 46L444 57 452 67Q441 73 428 67T405 68Z"
              fill="#dd6c3b"
            />
          </>
        )}
        <g stroke="#335f4e" strokeWidth="2" strokeLinecap="round">
          <path d="M264 50q6-1 10 5 3-6 10-6m-40 14q5 0 7 4 3-4 8-4m48-26q4-1 7 3 2-4 6-4" />
        </g>
        {[
          [112, 189, 1.1],
          [142, 184, 0.7],
          [173, 190, 1.4],
          [203, 193, 0.95],
          [469, 178, 1.1],
          [497, 181, 1.8],
          [530, 184, 1.4],
          [231, 201, 0.68],
          [453, 203, 0.8],
          [76, 203, 0.79],
          [521, 210, 1.2],
        ].map(([x, y, s], i) => (
          <use
            key={x}
            href={`#${id}-pine`}
            transform={`translate(${x} ${y}) scale(${s})`}
            fill={i > 6 ? "#103e34" : "#215c49"}
          />
        ))}
        <path
          d="M0 200Q151 157 282 200M410 200Q458 153 540 163V200"
          fill="#174d3f"
        />
      </g>
    </svg>
  );
}
