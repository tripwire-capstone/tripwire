import Placeholder from '../components/Placeholder';

export default function Traces() {
  return (
    <Placeholder
      title="Traces"
      shows={[
        'Every trace in the time range, newest first: time, the start of the input and output, and the signals that fired',
        'Search, a time range, and filters (signals fired or not, status, user, conversation)',
        'Click a trace to read the whole conversation and its steps, with cited spans flagged',
      ]}
    />
  );
}
