/**
 * Mixed tests for smaller components.
 *
 * RequirementPreview — exclude checkbox toggles, edit/save flow.
 * FileUpload — rejects non-PDF/DOCX, accepts PDF.
 * i18n fmt — placeholder interpolation works.
 */
import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";

import { FileUpload } from "@/components/FileUpload";
import { RequirementPreview } from "@/components/RequirementPreview";
import { fmt } from "@/i18n";
import type { IntakeRequirement } from "@/api/types";
import { renderWithProviders } from "@/test-utils/render";

const REQS: IntakeRequirement[] = [
  {
    requirement_id: "req_001",
    text: "The platform must support UEBA natively.",
    section_path: ["Section 1"],
    inferred_product_scope: ["xsiam"],
    page_number: 1,
    is_excluded: false,
  },
  {
    requirement_id: "req_002",
    text: "Detection rules should be customizable.",
    section_path: ["Section 1"],
    inferred_product_scope: ["xsiam"],
    page_number: 2,
    is_excluded: false,
  },
];

describe("RequirementPreview", () => {
  it("renders all rows and excludes via checkbox", () => {
    let current = REQS;
    const onChange = vi.fn((next: IntakeRequirement[]) => {
      current = next;
    });
    const { rerender } = renderWithProviders(
      <RequirementPreview
        intakeId="i1"
        filename="rfp.pdf"
        requirements={current}
        onChange={onChange}
      />,
      { initialLanguage: "en" },
    );
    expect(screen.getAllByTestId("requirement-row")).toHaveLength(2);
    // Uncheck the first row.
    const firstRow = screen.getAllByTestId("requirement-row")[0];
    const cbox = within(firstRow).getByRole("checkbox");
    fireEvent.click(cbox);
    expect(onChange).toHaveBeenCalled();
    const next = onChange.mock.calls[0][0];
    expect(next[0].is_excluded).toBe(true);
    expect(next[1].is_excluded).toBe(false);
  });

  it("edits row text and persists via Save", () => {
    let current = REQS;
    const onChange = vi.fn((next: IntakeRequirement[]) => {
      current = next;
    });
    renderWithProviders(
      <RequirementPreview
        intakeId="i1"
        filename="rfp.pdf"
        requirements={current}
        onChange={onChange}
      />,
      { initialLanguage: "en" },
    );
    fireEvent.click(screen.getAllByText("Edit")[0]);
    const textarea = screen.getByDisplayValue(REQS[0].text);
    fireEvent.change(textarea, {
      target: { value: "Updated requirement text" },
    });
    fireEvent.click(screen.getByText("Save"));
    expect(onChange).toHaveBeenCalled();
    const last = onChange.mock.calls.at(-1)![0];
    expect(last[0].text).toBe("Updated requirement text");
  });
});

describe("FileUpload", () => {
  it("accepts a PDF file and calls onFile", () => {
    const onFile = vi.fn();
    renderWithProviders(<FileUpload onFile={onFile} />, {
      initialLanguage: "en",
    });
    const input = screen.getByTestId("file-upload-input");
    const pdf = new File([new Uint8Array(8)], "test.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(input, { target: { files: [pdf] } });
    expect(onFile).toHaveBeenCalledWith(pdf);
  });

  it("rejects a non-PDF/DOCX with a visible error", () => {
    const onFile = vi.fn();
    renderWithProviders(<FileUpload onFile={onFile} />, {
      initialLanguage: "en",
    });
    const input = screen.getByTestId("file-upload-input");
    const txt = new File([new Uint8Array(8)], "notes.txt", {
      type: "text/plain",
    });
    fireEvent.change(input, { target: { files: [txt] } });
    expect(onFile).not.toHaveBeenCalled();
    expect(screen.getByTestId("file-upload-error")).toBeInTheDocument();
  });
});

describe("i18n fmt", () => {
  it("substitutes named placeholders", () => {
    expect(
      fmt("{n} requirements extracted from {filename}", {
        n: 5,
        filename: "rfp.pdf",
      }),
    ).toBe("5 requirements extracted from rfp.pdf");
  });

  it("leaves unknown placeholders intact", () => {
    expect(fmt("{a} and {b}", { a: 1 })).toBe("1 and {b}");
  });
});
