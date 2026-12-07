"use client"

import { useEffect, useRef, useState } from "react"
import Link from "next/link"
import { Search, X } from "lucide-react"
import { Card } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { api, ApiError, type ChatResponse } from "@/lib/api"
import { ResultCard } from "@/components/chat/ResultCard"
import { PrototypeNotice } from "@/components/safety/Notices"

/** P6.9 / D7: structured checker — autocomplete over the 377 canonical symptoms, then POST /predict. */
export default function SymptomsPage() {
  const [query, setQuery] = useState("")
  const [found, setFound] = useState<{ q: string; list: string[] }>({ q: "", list: [] })
  const [open, setOpen] = useState(false)
  const [highlight, setHighlight] = useState(0)
  const [selected, setSelected] = useState<string[]>([])
  const [result, setResult] = useState<ChatResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  const trimmed = query.trim()
  // Suggestions are shown only for the query they were fetched for (derived, not reset in an effect).
  const suggestions =
    trimmed.length >= 2 && found.q === trimmed ? found.list.filter((s) => !selected.includes(s)).slice(0, 10) : []

  useEffect(() => {
    if (trimmed.length < 2) return
    const ctrl = new AbortController()
    const t = setTimeout(() => {
      api
        .symptoms(trimmed, ctrl.signal)
        .then((list) => {
          setFound({ q: trimmed, list })
          setHighlight(0)
          setOpen(true)
        })
        .catch((e) => {
          if (!(e instanceof DOMException)) setFound({ q: trimmed, list: [] })
        })
    }, 200)
    return () => {
      clearTimeout(t)
      ctrl.abort()
    }
  }, [trimmed])

  const add = (s: string) => {
    if (!selected.includes(s)) setSelected((prev) => [...prev, s])
    setQuery("")
    setOpen(false)
    inputRef.current?.focus()
  }

  const remove = (s: string) => setSelected((prev) => prev.filter((x) => x !== s))

  const analyse = async () => {
    if (selected.length === 0) return
    setLoading(true)
    setError(null)
    try {
      setResult(await api.predict(selected))
    } catch (e) {
      setResult(null)
      setError(e instanceof ApiError ? e.message : "Analysis failed. Please try again.")
    } finally {
      setLoading(false)
    }
  }

  return (
    <main className="min-h-screen bg-slate-50 pt-24 pb-20">
      <section className="px-4 sm:px-6 lg:px-8">
        <div className="max-w-3xl mx-auto">
          <h1 className="text-3xl md:text-4xl font-bold text-slate-900 mb-3">Symptom Checker</h1>
          <p className="text-slate-600 mb-8">
            Pick your symptoms from the list. MedLink ranks possible conditions and suggests the kind of doctor to see.
            Prefer to describe it in your own words? Use the{" "}
            <Link href="/ai-assistant" className="text-green-700 underline">
              AI Assistant
            </Link>
            .
          </p>

          <Card className="overflow-hidden rounded-2xl">
            <PrototypeNotice />
            <div className="p-6 md:p-8 space-y-6">
              <div className="relative">
                <label htmlFor="symptom-search" className="block text-sm font-semibold mb-2">
                  Add a symptom
                </label>
                <div className="relative">
                  <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400 w-5 h-5" />
                  <input
                    id="symptom-search"
                    ref={inputRef}
                    value={query}
                    autoComplete="off"
                    role="combobox"
                    aria-expanded={open && suggestions.length > 0}
                    aria-controls="symptom-options"
                    onChange={(e) => setQuery(e.target.value)}
                    onFocus={() => suggestions.length && setOpen(true)}
                    onBlur={() => setTimeout(() => setOpen(false), 150)}
                    onKeyDown={(e) => {
                      if (!suggestions.length) return
                      if (e.key === "ArrowDown") {
                        e.preventDefault()
                        setHighlight((h) => Math.min(h + 1, suggestions.length - 1))
                      } else if (e.key === "ArrowUp") {
                        e.preventDefault()
                        setHighlight((h) => Math.max(h - 1, 0))
                      } else if (e.key === "Enter") {
                        e.preventDefault()
                        add(suggestions[highlight])
                      } else if (e.key === "Escape") setOpen(false)
                    }}
                    placeholder="Type at least 2 letters, e.g. head, fever, cough"
                    className="w-full pl-10 pr-4 py-3 border border-input rounded-xl focus:outline-none focus:ring-2 focus:ring-green-500"
                  />
                </div>
                {open && suggestions.length > 0 && (
                  <ul
                    id="symptom-options"
                    role="listbox"
                    className="absolute z-20 mt-1 w-full bg-white border border-slate-200 rounded-xl shadow-lg max-h-64 overflow-y-auto"
                  >
                    {suggestions.map((s, i) => (
                      <li
                        key={s}
                        role="option"
                        aria-selected={i === highlight}
                        onMouseDown={(e) => {
                          e.preventDefault()
                          add(s)
                        }}
                        className={`px-4 py-2 cursor-pointer text-sm ${i === highlight ? "bg-green-50 text-green-900" : ""}`}
                      >
                        {s}
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div>
                <p className="text-sm font-semibold mb-2">Selected ({selected.length})</p>
                {selected.length === 0 ? (
                  <p className="text-sm text-slate-500">No symptoms selected yet.</p>
                ) : (
                  <div className="flex flex-wrap gap-2">
                    {selected.map((s) => (
                      <span key={s} className="flex items-center gap-2 bg-green-600 text-white px-3 py-1.5 rounded-full text-sm">
                        {s}
                        <button onClick={() => remove(s)} aria-label={`Remove ${s}`} className="hover:opacity-70">
                          <X size={14} />
                        </button>
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div className="flex gap-2">
                <Button
                  onClick={analyse}
                  disabled={selected.length === 0 || loading}
                  className="flex-1 bg-green-600 hover:bg-green-700 rounded-xl py-6 text-base font-bold"
                >
                  {loading ? "Analysing…" : "Analyse"}
                </Button>
                {(selected.length > 0 || result) && (
                  <Button
                    variant="outline"
                    className="rounded-xl py-6"
                    onClick={() => {
                      setSelected([])
                      setResult(null)
                      setError(null)
                    }}
                  >
                    Start over
                  </Button>
                )}
              </div>

              {error && (
                <p className="text-sm text-red-600" role="alert">
                  {error}
                </p>
              )}
            </div>
          </Card>

          {result && (
            <Card className="mt-6 p-6 rounded-2xl">
              <ResultCard data={result} />
            </Card>
          )}
        </div>
      </section>
    </main>
  )
}
