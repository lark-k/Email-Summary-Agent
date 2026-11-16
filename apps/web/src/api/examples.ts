/** A redacted reference example built from a thread confirmed as an example. */
export interface ExampleItem {
  id: number;
  confirmation_id: number;
  thread_id: number;
  category: string;
  subject: string | null;
  text: string;
  reason: Record<string, unknown> | null;
  redaction_policy: Record<string, unknown>;
  content_hash: string;
  created_by_id: number;
  created_at: string;
}
