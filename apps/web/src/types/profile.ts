export type Profile = {
  fullName: string;
  /** WhatsApp number in international form, for example +923001234567. */
  phone: string | null;
  phoneVerified: boolean;
};
