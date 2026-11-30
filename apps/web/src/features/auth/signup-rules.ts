/** What a sign-up form checks before it asks Supabase. Pure, so it can be tested without a browser. */
export const MIN_PASSWORD_LENGTH = 8;
export const MAX_PASSWORD_LENGTH = 72; // longer passwords are cut by bcrypt, so a longer one would not mean what the person typed

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

/** The first thing wrong with the form, in plain words, or null when it can be sent. */
export function validateSignup(email: string, password: string, confirm: string): string | null {
  const address = email.trim();
  if (address.length === 0 || address.length > 254 || !EMAIL.test(address)) return "Enter a valid email address.";
  if (password.length < MIN_PASSWORD_LENGTH) return `The password needs at least ${MIN_PASSWORD_LENGTH} characters.`;
  if (password.length > MAX_PASSWORD_LENGTH) return `The password can have at most ${MAX_PASSWORD_LENGTH} characters.`;
  if (password.trim().length === 0) return "The password cannot be only spaces.";
  if (password.toLowerCase() === address.toLowerCase()) return "The password cannot be the same as the email address.";
  if (password !== confirm) return "The two passwords are not the same.";
  return null;
}

/** Kept for the older flow that waited for a confirmation email; sign-up now logs the person in at once and does not use it. */
export function signupOutcome(hasSession: boolean): { kind: "in" | "check_email"; message: string } {
  return hasSession
    ? { kind: "in", message: "Your account is ready." }
    : { kind: "check_email", message: "Check your email and press the link to confirm your account. Then log in." };
}
