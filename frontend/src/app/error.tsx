"use client";

import { useEffect } from "react";

export default function ErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col items-start justify-center gap-4 px-6">
      <h1 className="text-xl font-semibold">Something went wrong</h1>
      <p className="text-sm leading-6 text-slate-600 dark:text-slate-400">
        The page hit an unexpected error. Trying again usually fixes it.
      </p>
      <button
        type="button"
        onClick={reset}
        className="rounded-[8px] bg-blue-600 px-4 py-3 text-sm font-semibold text-white transition hover:bg-blue-700"
      >
        Try again
      </button>
    </main>
  );
}
