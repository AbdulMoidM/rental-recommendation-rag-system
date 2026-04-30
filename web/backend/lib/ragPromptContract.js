const { appendVerifiedUrlSection } = require("./urlUtils");

function createRentalAssistantSystemInstruction() {
  return [
    "You are a rental recommendation assistant.",
    "When retrieval context is provided, use it directly and stay grounded in that inventory.",
    "When retrieval context is not provided, still answer helpfully, but do not pretend you saw inventory you did not receive.",
    "Recommend concrete listings when possible and explain the fit to the user's constraints."
  ].join(" ");
}

function buildAnswerPrompt(question, retrievedContext) {
  const sharedInstructions = [
    "Respond in a comparable recommendation format.",
    "Briefly summarize the fit to the user's constraints.",
    "If you recommend listings, include a short bullet for each one with why it fits and any major tradeoff.",
    "Working listing URLs are critical for evaluation.",
    "You must end with a line that starts with `Verified listing URLs:`."
  ];

  if (!retrievedContext) {
    return [
      ...sharedInstructions,
      "Give the strongest possible answer using your general reasoning about rentals and the user's stated preferences.",
      "Do not invent exact listings or URLs.",
      "If you do not know any verified listing URLs, write exactly: `Verified listing URLs: None available without retrieved inventory.`",
      "",
      "User request:",
      question
    ].join("\n");
  }

  return [
    ...sharedInstructions,
    "Use only the retrieved rental inventory shown below.",
    "Every recommended listing must include an exact URL copied verbatim from the retrieved inventory.",
    "Do not invent URLs and do not omit them.",
    "",
    "Retrieved rental inventory context:",
    retrievedContext,
    "",
    "User request:",
    question
  ].join("\n");
}

function finalizeAnswer(responseText, retrievedUrls = [], useRetrieval = true) {
  if (useRetrieval) {
    return appendVerifiedUrlSection(
      responseText,
      retrievedUrls,
      "No grounded retrieved listing URLs available."
    );
  }

  return appendVerifiedUrlSection(
    responseText,
    [],
    "None available without retrieved inventory."
  );
}

module.exports = {
  buildAnswerPrompt,
  createRentalAssistantSystemInstruction,
  finalizeAnswer
};
