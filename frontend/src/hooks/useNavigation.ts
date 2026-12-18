import { useEffect, useLayoutEffect, useRef, useState } from "react";

export type Navigate = (path: string, replace?: boolean) => void;

function current() {
  return window.location.pathname + window.location.hash;
}

export function useNavigation() {
  const [path, setPath] = useState(current);
  const last = useRef<Record<string, string>>({});
  const positions = useRef(new Map<string, number>());
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    const previous = history.scrollRestoration;
    history.scrollRestoration = "manual";
    function restore() {
      setPath(current());
    }
    window.addEventListener("popstate", restore);
    return () => {
      history.scrollRestoration = previous;
      window.removeEventListener("popstate", restore);
    };
  }, []);

  const base = path.split("#")[0];
  useLayoutEffect(() => {
    if (!heading.current) return;
    const switcher = document.activeElement?.closest(".section-switch, .steps");
    if (switcher && !switcher.closest("[hidden]")) return;
    heading.current.focus({ preventScroll: true });
    window.scrollTo(0, positions.current.get(base) ?? 0);
  }, [base]);

  useLayoutEffect(() => {
    if (path === "/") return;
    const root = base.split("/")[1];
    last.current[root] = path;
    if (base === "/jobs") last.current.discovery = path;
    const remember = () => positions.current.set(base, window.scrollY);
    window.addEventListener("scroll", remember);
    return () => window.removeEventListener("scroll", remember);
  }, [path]);

  const navigate: Navigate = (to, replace = false) => {
    // A completed request must not redirect someone who already left the view.
    if (to === current() || path !== current()) return;
    if (replace) history.replaceState(null, "", to);
    else history.pushState(null, "", to);
    setPath(to);
  };
  function reset() {
    last.current = {};
    positions.current.clear();
    history.replaceState(null, "", "/");
    setPath("/");
  }
  return { path, base, last: last.current, heading, navigate, reset };
}
