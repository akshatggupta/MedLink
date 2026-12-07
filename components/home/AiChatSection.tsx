"use client";

import { Sparkles } from "lucide-react";
import { motion } from "framer-motion";
import { ChatInterface } from "@/components/ai/ChatInterface";

/** P6.8: the landing-page chat uses the same component (and result card) in compact mode. */
export function AiChatSection() {
    return (
        <section className="py-24 relative overflow-hidden bg-black/5">
            <div className="container px-4 mx-auto">
                <div className="max-w-4xl mx-auto">
                    <div className="text-center mb-12">
                        <motion.div
                            initial={{ opacity: 0, y: 20 }}
                            whileInView={{ opacity: 1, y: 0 }}
                            viewport={{ once: true }}
                            className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-blue-500/10 text-blue-500 text-sm font-medium mb-4"
                        >
                            <Sparkles className="w-4 h-4" />
                            <span>AI Health Assistant</span>
                        </motion.div>
                        <motion.h2
                            initial={{ opacity: 0, y: 20 }}
                            whileInView={{ opacity: 1, y: 0 }}
                            viewport={{ once: true }}
                            transition={{ delay: 0.1 }}
                            className="text-3xl md:text-4xl font-bold mb-4"
                        >
                            Describe how you feel
                        </motion.h2>
                        <motion.p
                            initial={{ opacity: 0, y: 20 }}
                            whileInView={{ opacity: 1, y: 0 }}
                            viewport={{ once: true }}
                            transition={{ delay: 0.2 }}
                            className="text-muted-foreground"
                        >
                            Tell the assistant your symptoms in plain words. It lists possible conditions (not a diagnosis),
                            explains them from trusted health sources, and suggests the right kind of doctor.
                        </motion.p>
                    </div>

                    <motion.div
                        initial={{ opacity: 0, y: 40 }}
                        whileInView={{ opacity: 1, y: 0 }}
                        viewport={{ once: true }}
                        transition={{ delay: 0.3 }}
                    >
                        <ChatInterface compact />
                    </motion.div>
                </div>
            </div>
        </section>
    );
}
