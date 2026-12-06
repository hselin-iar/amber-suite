/**
 * Profile header (§P.9): the `profile_active` payload of the latest check_profile result, the
 * envelope's `run.profile_hash` and `model_runtime`, and `GET /v1/profile` when no result is read.
 * Hover a hash for the full value.
 */
import type { Envelope, ProfileActivePayload } from "@/contract";
import type { ProfileInfo } from "@/lib/api";
import { shortHash, shown, type Typed } from "./selectors";

export function ProfileHeader({
  active,
  profile,
  envelope,
}: {
  active: Typed<ProfileActivePayload> | null;
  profile: ProfileInfo | null;
  envelope: Envelope | null;
}) {
  const p = active?.payload ?? null;
  const hash = p?.profile_hash ?? profile?.hash ?? null;
  const rt = envelope?.model_runtime ?? null;
  return (
    <section className="side-card dp-profile" data-testid="dp-profile" aria-label="Profile">
      <h3>Profile</h3>
      <dl className="kv">
        <dt>profile</dt>
        <dd>{p ? <strong>{p.profile_id ?? "not recorded"}</strong> : profile ? `${profile.id} (${profile.kind})` : "not loaded"}</dd>
        {p && (
          <>
            <dt>kind</dt>
            <dd>{p.profile_kind}</dd>
            <dt>version</dt>
            <dd>{p.version}</dd>
            <dt>web mode</dt>
            <dd>{p.web_mode}</dd>
            <dt>compose file</dt>
            <dd className="mono">{shown(p.compose_file)}</dd>
            <dt>class registry</dt>
            <dd className="mono">{p.class_registry_version}</dd>
          </>
        )}
        <dt>profile hash</dt>
        <dd className="mono" data-testid="dp-profile-hash" title={hash ?? undefined}>
          {shortHash(hash)}
        </dd>
        {envelope && (
          <>
            <dt>run profile hash</dt>
            <dd className="mono" title={envelope.run.profile_hash}>{shortHash(envelope.run.profile_hash)}</dd>
            <dt>model runtime</dt>
            <dd>{rt ? `${rt.provider}/${rt.model} (${rt.location})` : "not recorded"}</dd>
          </>
        )}
        {p && (
          <>
            <dt>hardware</dt>
            <dd>{p.hardware ? `${p.hardware.os} · ${p.hardware.cpu} · ${shown(p.hardware.gpu_name)} · ${p.hardware.runtime}` : "not recorded"}</dd>
          </>
        )}
      </dl>
      {!p && <p className="note">No check_profile result read; the model registry and allowlist come from <code>deployment.check_profile</code>.</p>}
      {p && (
        <table className="ledger" aria-label="Model registry">
          <thead>
            <tr><th>alias</th><th>model</th><th>weights</th><th>quant</th><th>server</th><th>ctx tokens</th><th>licence</th></tr>
          </thead>
          <tbody>
            {p.model_registry.length === 0 ? (
              <tr><td colSpan={7} className="note">No model registered.</td></tr>
            ) : (
              p.model_registry.map((m) => (
                <tr key={m.alias}>
                  <td>{m.alias}</td>
                  <td>{m.provider}/{m.model_id} ({m.location})</td>
                  <td className="mono" title={m.weights_sha256 ?? undefined}>{shortHash(m.weights_sha256)}</td>
                  <td>{shown(m.quant)}</td>
                  <td>{shown(m.server_version)}</td>
                  <td>{m.ctx_tokens_configured}</td>
                  <td>{m.licence}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      )}
    </section>
  );
}
