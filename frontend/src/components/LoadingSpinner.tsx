export default function LoadingSpinner({ message }: { message?: string }) {
  return (
    <div className="flex flex-col items-center justify-center py-12">
      <div className="h-8 w-8 border-2 border-zinc-300 border-t-zinc-800 rounded-full animate-spin" />
      {message && (
        <p className="mt-3 text-sm text-zinc-500">{message}</p>
      )}
    </div>
  );
}
