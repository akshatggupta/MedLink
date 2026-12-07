"use client"

import { useEffect, useRef, useState } from "react"
import { motion } from "framer-motion"
import { Bot, LocateFixed, Send, Sparkles, User } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { cn } from "@/lib/utils"
import { api, ApiError, type ChatRequest, type ChatResponse } from "@/lib/api"
import { ResultCard } from "@/components/chat/ResultCard"
import { PrototypeNotice } from "@/components/safety/Notices"

const MAX_LEN = 1000 // P7.13: message limit, matches the backend

interface Message {
  id: string
  role: "user" | "assistant"
  content: string
  result?: ChatResponse
  error?: boolean
}

let counter = 0
const nextId = () => `${Date.now()}-${++counter}`

const GREETING =
  "Hello! Describe how you are feeling in your own words — for example, “I have had a fever and a sore throat for two days”. I will list the symptoms I recognise, show possible conditions, and suggest the right kind of doctor."

export function ChatInterface({ compact = false }: { compact?: boolean }) {
  const [messages, setMessages] = useState<Message[]>([{ id: "greeting", role: "assistant", content: GREETING }])
  const [input, setInput] = useState("")
  const [isTyping, setIsTyping] = useState(false)
  // P6.6: session id lives in component state only, so a reload starts a new session.
  const [sessionId, setSessionId] = useState<string | undefined>(undefined)
  const [useLocation, setUseLocation] = useState(false)
  const [coords, setCoords] = useState<{ lat: number; lng: number } | null>(null)
  const [locationNote, setLocationNote] = useState<string | null>(null)
  const scrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" })
  }, [messages, isTyping])

  const toggleLocation = () => {
    if (useLocation) {
      setUseLocation(false)
      setCoords(null)
      setLocationNote(null)
      return
    }
    if (!("geolocation" in navigator)) {
      setLocationNote("Location is not available in this browser.")
      return
    }
    setLocationNote("Asking for your location…")
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setCoords({ lat: pos.coords.latitude, lng: pos.coords.longitude })
        setUseLocation(true)
        setLocationNote("Using your location to find nearby doctors (not stored).")
      },
      () => {
        setUseLocation(false)
        setLocationNote("Location permission denied — doctors will not be sorted by distance.")
      },
      { timeout: 10000, maximumAge: 300000 },
    )
  }

  const send = async (text: string, followUp?: ChatRequest["follow_up_answer"]) => {
    const message = text.trim().slice(0, MAX_LEN)
    if (!message || isTyping) return
    setMessages((prev) => [...prev, { id: nextId(), role: "user", content: message }])
    setIsTyping(true)
    try {
      const body: ChatRequest = { message, session_id: sessionId }
      if (useLocation && coords) {
        body.lat = coords.lat
        body.lng = coords.lng
      }
      if (followUp) body.follow_up_answer = followUp
      const result = await api.chat(body)
      if (result.session_id) setSessionId(result.session_id)
      setMessages((prev) => [...prev, { id: nextId(), role: "assistant", content: result.reply, result }])
    } catch (e) {
      const msg =
        e instanceof ApiError ? e.message : "Sorry, something went wrong. Please try again in a moment."
      setMessages((prev) => [...prev, { id: nextId(), role: "assistant", content: msg, error: true }])
    } finally {
      setIsTyping(false)
    }
  }

  const handleSend = () => {
    const text = input
    setInput("")
    void send(text)
  }

  const lastAssistantId = [...messages].reverse().find((m) => m.role === "assistant")?.id

  return (
    <div
      className={cn(
        "flex flex-col bg-white rounded-2xl shadow-xl border border-slate-100 overflow-hidden",
        compact ? "h-[560px]" : "h-[720px]",
      )}
      data-testid="chat"
    >
      {/* Header */}
      <div className="bg-gradient-to-r from-green-600 to-cyan-500 p-4 flex items-center gap-3 text-white">
        <div className="w-10 h-10 rounded-full bg-white/20 flex items-center justify-center backdrop-blur-sm">
          <Sparkles className="w-5 h-5" />
        </div>
        <div className="flex-grow">
          <h3 className="font-bold">MedLink AI</h3>
          <p className="text-xs text-green-100">Symptom triage support · research prototype</p>
        </div>
        <button
          type="button"
          onClick={toggleLocation}
          title="Use my location to find nearby doctors"
          className={cn(
            "flex items-center gap-1 text-xs rounded-full px-3 py-1.5 border transition-colors",
            useLocation ? "bg-white text-green-700 border-white" : "bg-white/10 border-white/30 hover:bg-white/20",
          )}
        >
          <LocateFixed className="w-3.5 h-3.5" />
          <span className="hidden sm:inline">{useLocation ? "Location on" : "Use location"}</span>
        </button>
      </div>

      {/* P7.5 permanent notice */}
      <PrototypeNotice />
      {locationNote && <p className="text-[11px] text-slate-500 bg-slate-50 px-4 py-1 border-b">{locationNote}</p>}

      {/* Messages */}
      <div ref={scrollRef} className="flex-grow overflow-y-auto p-4 space-y-4 bg-slate-50">
        {messages.map((message) => (
          <motion.div
            key={message.id}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            className={cn(
              "flex gap-3",
              message.role === "user" ? "ml-auto flex-row-reverse max-w-[80%]" : compact ? "max-w-full" : "max-w-[92%]",
            )}
          >
            <div
              className={cn(
                "w-8 h-8 rounded-full flex items-center justify-center shrink-0",
                message.role === "user" ? "bg-green-100" : "bg-cyan-100",
              )}
            >
              {message.role === "user" ? (
                <User className="w-4 h-4 text-green-600" />
              ) : (
                <Bot className="w-4 h-4 text-cyan-600" />
              )}
            </div>
            <div
              className={cn(
                "p-3 rounded-2xl text-sm leading-relaxed shadow-sm min-w-0",
                message.role === "user"
                  ? "bg-green-600 text-white rounded-tr-none"
                  : message.error
                    ? "bg-red-50 text-red-800 rounded-tl-none border border-red-100"
                    : "bg-white text-slate-700 rounded-tl-none border border-slate-100 w-full",
              )}
            >
              {message.result ? (
                <ResultCard
                  data={message.result}
                  compact={compact}
                  followUpDisabled={isTyping || message.id !== lastAssistantId}
                  onFollowUp={(answer, symptom) =>
                    send(answer ? "Yes" : "No", { symptom, answer })
                  }
                />
              ) : (
                <p className="whitespace-pre-line">{message.content}</p>
              )}
            </div>
          </motion.div>
        ))}

        {isTyping && (
          <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} className="flex gap-3 max-w-[80%]">
            <div className="w-8 h-8 rounded-full bg-cyan-100 flex items-center justify-center shrink-0">
              <Bot className="w-4 h-4 text-cyan-600" />
            </div>
            <div className="bg-white p-4 rounded-2xl rounded-tl-none border border-slate-100 shadow-sm flex gap-1">
              <span className="w-2 h-2 bg-slate-400 rounded-full animate-bounce" style={{ animationDelay: "0ms" }} />
              <span className="w-2 h-2 bg-slate-400 rounded-full animate-bounce" style={{ animationDelay: "150ms" }} />
              <span className="w-2 h-2 bg-slate-400 rounded-full animate-bounce" style={{ animationDelay: "300ms" }} />
            </div>
          </motion.div>
        )}
      </div>

      {/* Input */}
      <div className="p-4 bg-white border-t border-slate-100">
        <form
          onSubmit={(e) => {
            e.preventDefault()
            handleSend()
          }}
          className="flex gap-2"
        >
          <Input
            value={input}
            maxLength={MAX_LEN}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Describe your symptoms..."
            aria-label="Describe your symptoms"
            className="flex-grow rounded-full bg-slate-50 border-slate-200 focus-visible:ring-green-500"
          />
          <Button
            type="submit"
            size="icon"
            aria-label="Send"
            className="rounded-full bg-green-600 hover:bg-green-700 w-10 h-10 shrink-0"
            disabled={!input.trim() || isTyping}
          >
            <Send className="w-4 h-4" />
          </Button>
        </form>
        {input.length > MAX_LEN - 100 && (
          <p className="text-[11px] text-slate-400 mt-1 text-right">
            {input.length}/{MAX_LEN}
          </p>
        )}
      </div>
    </div>
  )
}
