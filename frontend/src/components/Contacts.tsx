import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { Contact, ContactFields } from "../types";

export function ContactForm({ name = "", accountOnly = false, onSave }: {
  name?: string; accountOnly?: boolean; onSave: (fields: ContactFields) => Promise<void>;
}) {
  const [fields, setFields] = useState({ name, unp: "", iban: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return (
    <form className="card contact-form" onSubmit={async event => {
      event.preventDefault();
      if (busy) return;
      setBusy(true);
      setError("");
      try { await onSave({ ...fields, name: fields.name.trim(), iban: fields.iban.replace(/\s/g, "").toUpperCase() }); }
      catch (error) { setError(error instanceof Error ? error.message : "Не удалось сохранить данные."); }
      finally { setBusy(false); }
    }}>
      {!accountOnly && <>
        <label>Имя или название<input required maxLength={120} value={fields.name}
          onChange={event => setFields({ ...fields, name: event.target.value })} /></label>
        <label>Демо-УНП<input required inputMode="numeric" pattern="[0-9]{9}" value={fields.unp}
          onChange={event => setFields({ ...fields, unp: event.target.value })} /></label>
      </>}
      <label>Демо-IBAN<input required maxLength={42} value={fields.iban}
        placeholder="BY00BPSB00000000000000000000" autoComplete="off" spellCheck={false}
        onChange={event => setFields({ ...fields, iban: event.target.value })} /></label>
      <p className="hint">28 символов, начинается с BY. Например: BY12BPSB30121962750177776666.</p>
      {error && <p role="alert" className="check-error">{error}</p>}
      <button type="submit" className="btn btn-primary" disabled={busy}>{accountOnly ? "Сохранить счёт" : "Сохранить контакт"}</button>
    </form>
  );
}

export function Contacts({ clientId, onBack }: { clientId: number; onBack: () => void }) {
  const [contacts, setContacts] = useState<Contact[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState("");
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  async function load() {
    const data = await api.contacts(clientId);
    setContacts(data.counterparties.filter(item => item.linked));
  }
  useEffect(() => { void load().catch(() => setError("Справочник недоступен.")); }, [clientId]);

  async function remove(contact: Contact) {
    if (deleting) return;
    setDeleting(contact.id);
    setDeleteError("");
    try {
      await api.deleteContact(clientId, contact.id);
      await load();
      setConfirming(null);
    } catch (err) {
      setDeleteError(err instanceof ApiError ? err.message : "Не удалось удалить контакт.");
    } finally {
      setDeleting(null);
    }
  }

  return (
    <>
      <button className="chip" type="button" onClick={onBack}>К платежам</button>
      <h1 className="page-title">Справочник</h1>
      <input className="contact-search" aria-label="Поиск контакта" placeholder="Часть имени или УНП" value={query} onChange={event => setQuery(event.target.value)} />
      <button className="btn btn-primary" type="button" onClick={() => setEditing(editing === "new" ? null : "new")}>Добавить контакт</button>
      {editing === "new" && <ContactForm onSave={async fields => {
        await api.saveContact(clientId, fields); await load(); setEditing(null);
      }} />}
      {error && <p role="alert" className="check-error">{error}</p>}
      {contacts.filter(item => `${item.name} ${item.unp}`.toLowerCase().includes(query.trim().toLowerCase())).map(item => (
        <section key={item.id} className="card directory-contact">
          <strong>{item.name}</strong>
          <small>УНП {item.unp}{item.private ? " · ваш контакт" : ""}</small>
          {item.accounts.map(iban => <small key={iban}>{iban}</small>)}
          <div className="contact-actions">
            <button type="button" className="chip" onClick={() => setEditing(editing === item.id ? null : item.id)}>Добавить счёт</button>
            <button type="button" className="chip chip-danger"
              onClick={() => { setConfirming(confirming === item.id ? null : item.id); setDeleteError(""); }}>
              {confirming === item.id ? "Не удалять" : "Удалить"}
            </button>
          </div>
          {editing === item.id && <ContactForm accountOnly onSave={async ({ iban }) => {
            await api.saveContact(clientId, { contact_id: item.id, iban }); await load(); setEditing(null);
          }} />}
          {confirming === item.id && (
            <div className="contact-delete-confirm" role="group" aria-label={`Удаление контакта ${item.name}`}>
              <p className="hint">
                {item.private
                  ? "Контакт будет удалён из вашего справочника. История платежей сохранится."
                  : "Контакт будет убран из вашего справочника. Общая запись демо-банка останется."}
                {" "}Действие выполняется только этой кнопкой.
              </p>
              {deleteError && <p className="check check-error" role="alert">✕ {deleteError}</p>}
              <div className="draft-actions">
                <button type="button" className="btn btn-ghost" disabled={deleting === item.id}
                  onClick={() => setConfirming(null)}>Отмена</button>
                <button type="button" className="btn btn-danger" disabled={deleting === item.id}
                  onClick={() => void remove(item)}>
                  {deleting === item.id ? "Удаляю…" : "Удалить контакт"}
                </button>
              </div>
            </div>
          )}
        </section>
      ))}
    </>
  );
}
