/**
 * Front-end safety wording. The backend (backend/app/safety_text.py) is the single source of the
 * disclaimer sent with every reply; FALLBACK_DISCLAIMER is shown only if a response arrives
 * without one (e.g. an older backend), so a reply is never rendered without the consult line.
 */

export const FALLBACK_DISCLAIMER =
  "MedLink is a research prototype, not a medical device. This is general information, not a diagnosis. Please consult a qualified doctor."

/** P7.5 — permanent notice in the chat UI (the paper states this itself). */
export const PROTOTYPE_NOTICE =
  "Research prototype — not a medical device and not clinically validated. Answers are generated automatically and are not reviewed by a clinician."

/** True when no language model wrote the text (the backend's template fallback). */
export function isTemplateProvider(provider: string | null | undefined): boolean {
  return !provider || provider === "template"
}

/**
 * Label shown under each answer, so a demo never passes one model off as another.
 * The template path is a normal, intended mode (no local LLM, no Groq key), not an error.
 */
export function providerCaption(provider: string | null | undefined): string {
  if (isTemplateProvider(provider)) return "Summary generated from retrieved sources (no language model)"
  return `Explanation written by: ${providerLabel(provider)}`
}

/** Human label for ChatResponse.llm_provider.*/
export function providerLabel(provider: string | null | undefined): string {
  switch (provider) {
    case "biomedlm_remote":
      return "BioMedLM (remote server)"
    case "biomedlm_local":
      return "BioMedLM (local)"
    case "groq":
      return "Groq · openai/gpt-oss-20b"
    case "mock":
      return "mock model (testing)"
    case "template":
    case undefined:
    case null:
    case "":
      return "template (no model)"
    default:
      return provider
  }
}

/** Version of the privacy notice shown at sign-up (the backend stores its own consent_version). */
export const PRIVACY_NOTICE_VERSION = "2026-12-07"
