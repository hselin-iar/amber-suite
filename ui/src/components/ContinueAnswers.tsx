"use client";
/** Outside a conversation: the way back to it, where the recorded answers are carried on. */
import Link from "next/link";
import { useThreads } from "@/lib/threads";

export function ContinueAnswers() {
  const answers = useThreads((s) => s.answers);
  const chats = [...new Set(answers.map((a) => a.chatId))];
  return (
    <>
      {chats.map((chatId) => {
        const count = answers.filter((a) => a.chatId === chatId).length;
        return (
          <p key={chatId} className="notice" role="status">
            {count} answer{count === 1 ? "" : "s"} recorded.{" "}
            <Link href={`/?t=${chatId}`}>Continue in the conversation</Link>
          </p>
        );
      })}
    </>
  );
}
