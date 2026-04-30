type PromptBubblesProps = {
  suggestions: string[];
  onSelect: (suggestion: string) => void;
  label?: string;
};

export function PromptBubbles({ suggestions, onSelect, label = "Suggestions" }: PromptBubblesProps) {
  if (!suggestions.length) {
    return null;
  }

  return (
    <section className="prompt-bubbles" aria-label={label}>
      <div className="prompt-bubbles-list">
        {suggestions.map((suggestion) => (
          <button key={suggestion} type="button" className="prompt-bubble" onClick={() => onSelect(suggestion)}>
            {suggestion}
          </button>
        ))}
      </div>
    </section>
  );
}
