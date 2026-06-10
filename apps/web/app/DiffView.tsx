"use client";

// Colored unified-diff renderer for approval modals: what a write/edit will
// actually change, instead of a JSON blob of the new file content.
export function DiffView({ diff }: { diff: string }) {
  return (
    <pre className="diff-view" style={{ maxHeight: 320, overflow: "auto", margin: 0 }}>
      {diff.split("\n").map((l, i) => {
        const color =
          l.startsWith("+") && !l.startsWith("+++") ? "#7ee787"
          : l.startsWith("-") && !l.startsWith("---") ? "#ff7b72"
          : l.startsWith("@@") ? "#79c0ff"
          : undefined;
        return (
          <div key={i} style={{ color, whiteSpace: "pre-wrap" }}>
            {l || " "}
          </div>
        );
      })}
    </pre>
  );
}
