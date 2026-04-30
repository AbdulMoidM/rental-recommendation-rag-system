"use client";

// Main chat surface for the frontend app.
// Loaded by web/frontend/app/page.tsx and served with `npm run start`.

import Link from "next/link";
import { FormEvent, TouchEvent, startTransition, useEffect, useMemo, useRef, useState } from "react";
import { PromptBubbles } from "./ui/PromptBubbles";
import { RecommendationCard } from "./ui/RecommendationCard";
import { RecommendationPanel } from "./ui/RecommendationPanel";
import { RichText } from "./ui/RichText";
import { RecommendationApiItem, RecommendationFeedback, RentalRecommendation, hydrateRecommendation } from "./ui/rentalUi";

type ChatMessage = {
  role: "user" | "assistant" | "system";
  content: string;
};

type ChatInterfaceProps = {
  apiUrl: string;
};

type ChatResponse = {
  answer?: string;
  listings?: RecommendationApiItem[];
  query?: string;
  metadata?: Record<string, unknown> | null;
};

type RecommendationAction = "save" | "remove";
type ListingMode = "recommended" | "saved";
type MobileSheetState = "collapsed" | "peek" | "full";

const SAVED_RECOMMENDATIONS_KEY = "rental-recommendation.savedCards";
const PROMPT_STARTERS = [
  "Find a student-friendly rental in Vancouver under $2200.",
  "Show pet-friendly rentals with parking near transit.",
  "Recommend safer listings and explain key tradeoffs."
];

function StreamingDots() {
  const [frame, setFrame] = useState(0);

  useEffect(() => {
    const intervalId = window.setInterval(() => {
      setFrame((current) => (current + 1) % 3);
    }, 420);

    return () => window.clearInterval(intervalId);
  }, []);

  return (
    <span className="streaming-dots" aria-label="Assistant is streaming a response">
      <span className={frame >= 0 ? "visible" : ""}>.</span>
      <span className={frame >= 1 ? "visible" : ""}>.</span>
      <span className={frame >= 2 ? "visible" : ""}>.</span>
    </span>
  );
}

function rerankRecommendations(recommendations: RentalRecommendation[]) {
  return [...recommendations]
    .sort(
      (left, right) =>
        right.matchScore + right.feedback.delta * 100 - (left.matchScore + left.feedback.delta * 100)
    )
    .map((recommendation, index) => ({
      ...recommendation,
      rank: index + 1
    }));
}

function applyFeedbackLocally(
  recommendations: RentalRecommendation[],
  listingId: string,
  feedback: RecommendationFeedback
) {
  if (feedback.removed) {
    return rerankRecommendations(recommendations.filter((recommendation) => recommendation.id !== listingId));
  }

  return rerankRecommendations(
    recommendations.map((recommendation) =>
      recommendation.id === listingId
        ? {
            ...recommendation,
            feedback
          }
        : recommendation
    )
  );
}

export function ChatInterface({ apiUrl }: ChatInterfaceProps) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState("");
  const [toastMessage, setToastMessage] = useState("");
  const [latestQuery, setLatestQuery] = useState("");
  const [recommendations, setRecommendations] = useState<RentalRecommendation[]>([]);
  const [savedRecommendations, setSavedRecommendations] = useState<RentalRecommendation[]>([]);
  const [sidebarMode, setSidebarMode] = useState<ListingMode>("recommended");
  const [mobileSheetMode, setMobileSheetMode] = useState<ListingMode>("recommended");
  const [mobileSheetState, setMobileSheetState] = useState<MobileSheetState>("collapsed");
  const [pendingFeedbackIds, setPendingFeedbackIds] = useState<string[]>([]);
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(false);
  const [hasSubmittedQuery, setHasSubmittedQuery] = useState(false);
  const messagesContainerRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const mobileSheetTouchStartRef = useRef<number | null>(null);
  const latestAssistantRowRef = useRef<HTMLDivElement | null>(null);
  const alignAssistantToTopRef = useRef(false);

  const savedIds = useMemo(
    () => new Set(savedRecommendations.map((recommendation) => recommendation.id)),
    [savedRecommendations]
  );

  const visibleRecommendations = useMemo(
    () =>
      recommendations.map((recommendation) => ({
        ...recommendation,
        feedback: {
          ...recommendation.feedback,
          saved: recommendation.feedback.saved || savedIds.has(recommendation.id)
        }
      })),
    [recommendations, savedIds]
  );

  const sidebarRecommendations = sidebarMode === "saved" ? savedRecommendations : visibleRecommendations;
  const savedCount = savedRecommendations.length;
  const composerStatus = error
    ? error
    : isLoading
      ? "Finding grounded matches..."
      : latestQuery
        ? `${visibleRecommendations.length} listing${visibleRecommendations.length === 1 ? "" : "s"} ready`
        : "Ask for a budget, neighborhood, or commute fit.";

  useEffect(() => {
    try {
      const rawSaved = window.localStorage.getItem(SAVED_RECOMMENDATIONS_KEY);
      if (!rawSaved) {
        return;
      }

      const parsed = JSON.parse(rawSaved) as RentalRecommendation[];
      if (Array.isArray(parsed)) {
        setSavedRecommendations(
          parsed
            .filter((recommendation) => recommendation?.id)
            .map((recommendation) => ({
              ...recommendation,
              feedback: { ...recommendation.feedback, saved: true }
            }))
        );
      }
    } catch {
      window.localStorage.removeItem(SAVED_RECOMMENDATIONS_KEY);
    }
  }, []);

  useEffect(() => {
    window.localStorage.setItem(SAVED_RECOMMENDATIONS_KEY, JSON.stringify(savedRecommendations));
  }, [savedRecommendations]);

  useEffect(() => {
    if (!toastMessage) {
      return;
    }

    const timeoutId = window.setTimeout(() => {
      setToastMessage("");
    }, 2400);

    return () => window.clearTimeout(timeoutId);
  }, [toastMessage]);

  const scrollLatestAssistantToTop = () => {
    requestAnimationFrame(() => {
      const container = messagesContainerRef.current;
      const messageRow = latestAssistantRowRef.current;

      if (!container || !messageRow) {
        return;
      }

      container.scrollTo({
        top: Math.max(0, messageRow.offsetTop - 2),
        behavior: "smooth"
      });
    });
  };

  useEffect(() => {
    if (!alignAssistantToTopRef.current) {
      return;
    }

    alignAssistantToTopRef.current = false;
    scrollLatestAssistantToTop();
  }, [messages]);

  useEffect(() => {
    if (!hasSubmittedQuery || !visibleRecommendations.length) {
      return;
    }

    setMobileSheetState((current) => (current === "collapsed" ? "peek" : current));
  }, [hasSubmittedQuery, visibleRecommendations.length]);

  const setLastAssistantMessage = (content: string) => {
    setMessages((currentMessages) => {
      const updatedMessages = [...currentMessages];
      const lastIndex = updatedMessages.length - 1;

      if (lastIndex >= 0 && updatedMessages[lastIndex].role === "assistant") {
        updatedMessages[lastIndex] = {
          ...updatedMessages[lastIndex],
          content
        };
      }

      return updatedMessages;
    });
  };

  const appendToLastAssistantMessage = (chunk: string) => {
    setMessages((currentMessages) => {
      const updatedMessages = [...currentMessages];
      const lastIndex = updatedMessages.length - 1;

      if (lastIndex >= 0 && updatedMessages[lastIndex].role === "assistant") {
        updatedMessages[lastIndex] = {
          ...updatedMessages[lastIndex],
          content: `${updatedMessages[lastIndex].content}${chunk}`
        };
      }

      return updatedMessages;
    });
  };

  const extractBackendErrorMessage = async (response: Response) => {
    let detail = "";

    try {
      const contentType = response.headers.get("content-type") || "";
      if (contentType.includes("application/json")) {
        const payload = (await response.json()) as Record<string, unknown>;
        const candidate =
          String(payload.error || payload.message || payload.detail || payload.details || "").trim();
        if (candidate) {
          detail = candidate;
        }
      } else {
        const textPayload = String(await response.text()).trim();
        if (textPayload) {
          detail = textPayload;
        }
      }
    } catch {
      detail = "";
    }

    return `Backend error: ${response.status} — ${detail || "request failed."}`;
  };

  const showToast = (message = "Request failed, please retry.") => {
    setToastMessage(message);
  };

  const handleFeedback = async (listingId: string, action: RecommendationAction) => {
    setPendingFeedbackIds((current) => Array.from(new Set([...current, listingId])));

    if (action === "save") {
      const sourceRecommendation =
        visibleRecommendations.find((recommendation) => recommendation.id === listingId) ||
        savedRecommendations.find((recommendation) => recommendation.id === listingId);

      if (sourceRecommendation) {
        const isAlreadySaved = savedIds.has(listingId);
        setSavedRecommendations((current) =>
          isAlreadySaved
            ? current.filter((recommendation) => recommendation.id !== listingId)
            : [
                {
                  ...sourceRecommendation,
                  feedback: { ...sourceRecommendation.feedback, saved: true }
                },
                ...current.filter((recommendation) => recommendation.id !== listingId)
              ]
        );
      }
    }

    try {
      const response = await fetch(`${apiUrl}/api/recommendations/feedback`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          listingId,
          action
        })
      });

      if (!response.ok) {
        throw new Error(await extractBackendErrorMessage(response));
      }

      const payload = (await response.json()) as { feedback?: RecommendationFeedback };
      if (!payload.feedback) {
        throw new Error("Feedback response was missing state.");
      }

      startTransition(() => {
        setRecommendations((current) => applyFeedbackLocally(current, listingId, payload.feedback as RecommendationFeedback));
      });
    } catch (feedbackError) {
      console.error("Feedback request failed:", feedbackError);
      showToast();
    } finally {
      setPendingFeedbackIds((current) => current.filter((id) => id !== listingId));
    }
  };

  const handleInputChange = (value: string) => {
    setInput(value);
    setHasSubmittedQuery(false);
  };

  const handleTextareaInput = () => {
    const textarea = textareaRef.current;
    if (!textarea) {
      return;
    }

    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(textarea.scrollHeight, 80)}px`;
  };

  const handleMobileSheetTouchStart = (event: TouchEvent<HTMLDivElement>) => {
    mobileSheetTouchStartRef.current = event.touches[0]?.clientY ?? null;
  };

  const handleMobileSheetTouchEnd = (event: TouchEvent<HTMLDivElement>) => {
    const startY = mobileSheetTouchStartRef.current;
    const endY = event.changedTouches[0]?.clientY;
    mobileSheetTouchStartRef.current = null;

    if (startY === null || typeof endY !== "number") {
      return;
    }

    const deltaY = startY - endY;
    if (deltaY > 34) {
      setMobileSheetState((current) => {
        if (current === "collapsed") {
          return "peek";
        }
        if (current === "peek") {
          return "full";
        }
        return current;
      });
    } else if (deltaY < -34) {
      setMobileSheetState((current) => {
        if (current === "full") {
          return "peek";
        }
        if (current === "peek") {
          return "collapsed";
        }
        return current;
      });
    }
  };

  const mobileSheetLabel =
    mobileSheetState === "collapsed"
      ? "Swipe up for listings"
      : mobileSheetState === "peek"
        ? "Drag up for full listings"
        : "Hide listings";

  const submitQuery = async (query: string) => {
    const trimmedInput = query.trim();
    if (!trimmedInput || isLoading) {
      return;
    }

    const historyForRequest = [...messages].filter((message) => message.role !== "system");
    const userMessage: ChatMessage = { role: "user", content: trimmedInput };
    const assistantPlaceholder: ChatMessage = { role: "assistant", content: "" };

    setError("");
    setInput("");
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }
    setIsLoading(true);
    setLatestQuery(trimmedInput);
    setHasSubmittedQuery(true);
    alignAssistantToTopRef.current = true;
    setMessages((currentMessages) => [...currentMessages, userMessage, assistantPlaceholder]);

    try {
      const response = await fetch(`${apiUrl}/api/chat`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          query: trimmedInput,
          history: historyForRequest
        })
      });

      if (!response.ok) {
        throw new Error(await extractBackendErrorMessage(response));
      }

      const contentType = response.headers.get("content-type") || "";

      if (contentType.includes("application/json")) {
        const payload = (await response.json()) as ChatResponse;
        const listingItems = Array.isArray(payload.listings) ? payload.listings : [];
        const answer = String(payload.answer || "").trim();

        startTransition(() => {
          setRecommendations(listingItems.map((recommendation) => hydrateRecommendation(recommendation)));
        });

        setLastAssistantMessage(answer || "No response was generated for this query.");
        if (typeof payload.query === "string" && payload.query.trim().length > 0) {
          setLatestQuery(payload.query.trim());
        }
        return;
      }

      if (!response.body) {
        throw new Error("Backend response did not include a readable body.");
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffered = "";
      let seenAnyToken = false;

      while (true) {
        const { value, done } = await reader.read();
        if (done) {
          break;
        }

        buffered += decoder.decode(value, { stream: true });
        const events = buffered.split("\n\n");
        buffered = events.pop() || "";

        for (const eventChunk of events) {
          const lines = eventChunk
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean);

          for (const line of lines) {
            if (!line.startsWith("data:")) {
              continue;
            }

            const rawValue = line.slice(5).trim();
            const parsed = JSON.parse(rawValue) as string;

            if (parsed === "[DONE]") {
              continue;
            }

            if (parsed.startsWith("[ERROR]")) {
              throw new Error(parsed.replace("[ERROR]", "").trim());
            }

            appendToLastAssistantMessage(parsed);
            seenAnyToken = true;
          }
        }
      }

      if (!seenAnyToken) {
        setLastAssistantMessage("No response was generated for this query.");
      }
    } catch (submissionError) {
      setRecommendations([]);
      const fallback = "Backend error: 500 — request failed.";
      const message = submissionError instanceof Error ? submissionError.message : fallback;
      console.error("Chat submission failed:", message);
      setError("");
      showToast();
      setMessages((currentMessages) => {
        const updatedMessages = [...currentMessages];
        const lastIndex = updatedMessages.length - 1;

        if (
          lastIndex >= 0 &&
          updatedMessages[lastIndex].role === "assistant" &&
          updatedMessages[lastIndex].content.trim().length === 0
        ) {
          updatedMessages.pop();
        }

        return updatedMessages;
      });
    } finally {
      setIsLoading(false);
    }
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void submitQuery(input);
  };

  const renderRecommendationList = (
    items: RentalRecommendation[],
    emptyMessage: string,
    listKey: string,
    compact = false
  ) => {
    if (isLoading && !items.length) {
      return <div className="recommendation-empty">Loading live matches...</div>;
    }

    if (!items.length) {
      return <div className="recommendation-empty">{emptyMessage}</div>;
    }

    return (
      <div className={compact ? "mobile-ranked-list" : "recommendation-grid"}>
        {items.map((recommendation) => (
          <RecommendationCard
            key={`${listKey}-${recommendation.id}`}
            recommendation={recommendation}
            onFeedback={handleFeedback}
            feedbackPending={pendingFeedbackIds.includes(recommendation.id)}
            compact={compact}
          />
        ))}
      </div>
    );
  };

  return (
    <main className="chat-shell">
      <section className={`chat-card ${isSidebarCollapsed ? "sidebar-collapsed" : ""}`}>
        <div className="conversation-pane">
          <header className="chat-header">
            <div className="chat-header-row">
              <div>
                <p className="chat-eyebrow">Rental assistant</p>
                <h1 className="chat-title">RAG Chatbot</h1>
              </div>
              <Link href="/map" className="surface-nav-link">
                Browse map
              </Link>
            </div>
            <p className="chat-subtitle">
              Ask for safer listings, budget tradeoffs, or transit-friendly neighborhoods and compare the best matches without leaving the conversation.
            </p>
          </header>

          <div className="chat-body">
            <div className="chat-messages" ref={messagesContainerRef}>
              {messages.length === 0 ? (
                <div className="chat-empty">
                  <article className="message-bubble system-message">
                    Ask about neighborhoods, budgets, commute tradeoffs, or renter preferences. Responses stream in real time from Gemini with rental context retrieved from the local vector index when it is available
                  </article>
                  <PromptBubbles
                    suggestions={PROMPT_STARTERS}
                    onSelect={(suggestion) => {
                      void submitQuery(suggestion);
                    }}
                    label="Starter prompts"
                  />
                </div>
              ) : (
                messages.map((message, index) => (
                  <div
                    key={`${message.role}-${index}`}
                    className={`message-row ${message.role}`}
                    ref={message.role === "assistant" && index === messages.length - 1 ? latestAssistantRowRef : null}
                  >
                    <article className="message-bubble">
                      {isLoading && message.role === "assistant" && !message.content ? (
                        <StreamingDots />
                      ) : (
                        <RichText text={message.content} />
                      )}
                    </article>
                  </div>
                ))
              )}
            </div>

            <div
              className={`mobile-sheet ${
                mobileSheetState === "collapsed"
                  ? "collapsed"
                  : mobileSheetState === "full"
                    ? "full"
                    : "open"
              }`}
              aria-label="Mobile listings drawer"
              onTouchStart={handleMobileSheetTouchStart}
              onTouchEnd={handleMobileSheetTouchEnd}
            >
              <button
                type="button"
                className="mobile-sheet-handle"
                onClick={() =>
                  setMobileSheetState((current) => {
                    if (current === "collapsed") {
                      return "peek";
                    }
                    if (current === "full") {
                      return "collapsed";
                    }
                    return "full";
                  })
                }
                aria-expanded={mobileSheetState !== "collapsed"}
              >
                <span className="mobile-sheet-grip" aria-hidden="true" />
                <span>{mobileSheetLabel}</span>
              </button>

              <div className="mobile-sheet-panel">
                <div className="mobile-sheet-tabs" aria-label="Mobile listing mode">
                  <button
                    type="button"
                    className={mobileSheetMode === "recommended" ? "active" : ""}
                    onClick={() => setMobileSheetMode("recommended")}
                  >
                    Listings
                  </button>
                  <button
                    type="button"
                    className={mobileSheetMode === "saved" ? "active" : ""}
                    onClick={() => setMobileSheetMode("saved")}
                  >
                    Saved {savedCount ? `(${savedCount})` : ""}
                  </button>
                </div>

                <div className="mobile-sheet-content">
                  {mobileSheetMode === "recommended" ? (
                    <>
                      <div className="mobile-tab-heading">
                        <p className="recommendation-panel-eyebrow">Listings</p>
                        <h2>{visibleRecommendations.length ? `${visibleRecommendations.length} live matches` : "Recommendation cards"}</h2>
                      </div>
                      {renderRecommendationList(
                        visibleRecommendations,
                        hasSubmittedQuery ? "No strong live matches came back for that query yet." : "Submit a rental question to load cards.",
                        "mobile-listings",
                        true
                      )}
                    </>
                  ) : (
                    <>
                      <div className="mobile-tab-heading">
                        <p className="recommendation-panel-eyebrow">Saved</p>
                        <h2>{savedCount ? `${savedCount} saved` : "Saved cards"}</h2>
                      </div>
                      {renderRecommendationList(
                        savedRecommendations,
                        "Saved listings will appear here after you tap the heart button.",
                        "mobile-saved",
                        true
                      )}
                    </>
                  )}
                </div>
              </div>
            </div>
          </div>

          <footer className="chat-footer">
            <form className="composer" onSubmit={handleSubmit}>
              <textarea
                ref={textareaRef}
                aria-label="Chat input"
                placeholder="Type your rental question here..."
                value={input}
                onChange={(event) => handleInputChange(event.target.value)}
                onInput={handleTextareaInput}
                disabled={isLoading}
              />

              <div className="composer-actions">
                <div className={`composer-status ${error ? "error" : ""}`}>
                  {composerStatus}
                </div>

                <button type="submit" disabled={isLoading || input.trim().length === 0}>
                  {isLoading ? "Streaming..." : "Send"}
                </button>
              </div>
            </form>
          </footer>
        </div>

        <div className="sidebar-region">
          <button
            type="button"
            className="sidebar-collapse-button"
            onClick={() => setIsSidebarCollapsed((current) => !current)}
            aria-expanded={!isSidebarCollapsed}
            aria-controls="recommendation-sidebar"
            aria-label={isSidebarCollapsed ? "Show cards" : "Hide cards"}
            title={isSidebarCollapsed ? "Show cards" : "Hide cards"}
          >
            <span aria-hidden="true">{isSidebarCollapsed ? "‹" : "›"}</span>
          </button>
          <div id="recommendation-sidebar" className="sidebar-panel-wrap" aria-hidden={isSidebarCollapsed}>
            <RecommendationPanel
              recommendations={sidebarRecommendations}
              mode={sidebarMode}
              savedCount={savedCount}
              isLoading={isLoading}
              error=""
              hasSearched={sidebarMode === "saved" ? true : latestQuery.length > 0}
              onModeChange={setSidebarMode}
              onFeedback={handleFeedback}
              pendingIds={pendingFeedbackIds}
            />
          </div>
        </div>
      </section>
      {toastMessage ? (
        <div className="chat-toast" role="status" aria-live="polite">
          {toastMessage}
        </div>
      ) : null}
    </main>
  );
}
