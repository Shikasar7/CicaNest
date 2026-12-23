/** A skill's full text, read before it is installed: it tells her what to do. */
export function SkillTexts({ skills }: { skills?: { name: string; text?: string }[] }) {
  const shown = (skills ?? []).filter((k) => k.text !== undefined)
  if (!shown.length) return null
  return (
    <div className="space-y-1">
      {shown.map((k) => (
        <details key={k.name} className="rounded border text-xs">
          <summary className="cursor-pointer px-2 py-1">技能「{k.name}」全文</summary>
          <pre className="max-h-60 overflow-y-auto whitespace-pre-wrap break-words border-t bg-muted/40 p-2 font-sans">
            {k.text}
          </pre>
        </details>
      ))}
    </div>
  )
}
