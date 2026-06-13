export default function ErrorMessage({
  message,
  retry,
}: {
  message: string;
  retry?: () => void;
}) {
  return (
    <div className="rounded-md border border-red-200 bg-red-50 px-4 py-3">
      <p className="text-sm text-red-700">{message}</p>
      {retry && (
        <button
          onClick={retry}
          className="mt-2 text-sm font-medium text-red-600 underline hover:text-red-800"
        >
          Try again
        </button>
      )}
    </div>
  );
}
