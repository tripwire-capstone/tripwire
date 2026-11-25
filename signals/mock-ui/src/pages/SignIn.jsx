import { useEffect } from 'react';
import { useSearchParams } from 'react-router-dom';
import { BASE_PATH } from '../basePath';
import { SessionWait, useSession } from '../components/Session';

// Where Laminar's own sign-in page leads (the load balancer redirects /sign-in here). The session
// signs the user in to Laminar with their Cognito email; then they go back to the Laminar page they
// asked for. Users never see Laminar's sign-in form.
export default function SignIn() {
  const session = useSession();
  const [params] = useSearchParams();
  const target = safeTarget(params.get('callbackUrl'));

  useEffect(() => {
    if (session.status === 'ready') window.location.replace(target);
  }, [session.status, target]);

  return <SessionWait session={session} />;
}

// Only a path on this site ("/project/..."), never another site ("//evil.example", "https://...").
function safeTarget(callbackUrl) {
  if (callbackUrl && callbackUrl.startsWith('/') && !callbackUrl.startsWith('//') && !callbackUrl.startsWith('/\\')) {
    return callbackUrl;
  }
  return BASE_PATH;
}
