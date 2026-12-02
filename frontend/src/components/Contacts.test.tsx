import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api";
import type { Contact } from "../types";
import { Contacts } from "./Contacts";

const contact: Contact = {
  id: "CP-001",
  name: "ООО Альфа",
  unp: "200000101",
  accounts: ["BY02BPSB30121962750139330000"],
  linked: true,
  private: false,
};

afterEach(() => vi.restoreAllMocks());

describe("Contacts", () => {
  it("deletes a contact only after the second explicit click", async () => {
    vi.spyOn(api, "contacts").mockResolvedValue({ counterparties: [contact] });
    const remove = vi.spyOn(api, "deleteContact").mockResolvedValue({
      id: contact.id, name: contact.name, removed: true, deleted: false, scope: "directory",
    });
    render(<Contacts clientId={20} onBack={() => {}} />);
    await screen.findByText(contact.name);

    fireEvent.click(screen.getByRole("button", { name: "Удалить" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Удалить контакт" }));

    await waitFor(() => expect(remove).toHaveBeenCalledWith(20, contact.id));
  });

  it("keeps the contact and explains when an active draft blocks deletion", async () => {
    vi.spyOn(api, "contacts").mockResolvedValue({ counterparties: [contact] });
    const remove = vi.spyOn(api, "deleteContact").mockRejectedValue(
      new ApiError("CONTACT_HAS_ACTIVE_PAYMENT", "Сначала подтвердите или отмените черновик pay_1."),
    );
    render(<Contacts clientId={20} onBack={() => {}} />);
    await screen.findByText(contact.name);

    fireEvent.click(screen.getByRole("button", { name: "Удалить" }));
    fireEvent.click(screen.getByRole("button", { name: "Удалить контакт" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Сначала подтвердите или отмените черновик");
    expect(screen.getByText(contact.name)).toBeInTheDocument();
    expect(remove).toHaveBeenCalledTimes(1);
  });
});
