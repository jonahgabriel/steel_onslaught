/**
 * App — PRESSURE DECK shell.
 *
 * Owns the client-side match transport (via `useTransport`): the WebSocket is a
 * dumb full-speed stream, and the transport paces it. The deck folds ONLY the
 * envelopes the transport releases, so pause/step/speed/match-switch affect the
 * arena, spec panels, river and odometer together. The UI never sends anything
 * back — it is a pure projection.
 */
import { useTransport } from "./lib/useTransport";
import PressureDeck from "./views/PressureDeck";

export default function App(): React.JSX.Element {
  const { subscribe, snapshot, controls } = useTransport();
  return <PressureDeck subscribe={subscribe} transport={snapshot} controls={controls} />;
}
