import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { message } from "antd";
import MicroscopicImageGallery from "./MicroscopicImageGallery";
import MicroscopicImageService from "../../../../services/microscopicImageService";
import type { MicroscopicImage } from "../../../../types/image";

vi.mock("../../../../services/microscopicImageService", () => ({
  default: {
    getSecureImageUrl: (url: string) => url,
    updateImage: vi.fn(),
    deleteImage: vi.fn(),
  },
}));
vi.mock("../../../../components/SecureImage", () => ({
  useSecureSrc: () => undefined,
}));

const mockDelete = MicroscopicImageService.deleteImage as ReturnType<typeof vi.fn>;
const mockUpdate = MicroscopicImageService.updateImage as ReturnType<typeof vi.fn>;

const image = {
  id: 3,
  specimen_id: 7,
  image_url: "microscopic_images/3.jpg",
  magnification: "10x",
  stain: "H&E",
  show_in_report: true,
} as MicroscopicImage;

const renderGallery = (ensureImageEditable: () => Promise<boolean>, onRefresh = vi.fn()) =>
  render(
    <MicroscopicImageGallery
      specimenId={7}
      images={[image]}
      isLocked={false}
      onRefresh={onRefresh}
      ensureImageEditable={ensureImageEditable}
    />,
  );

const confirmDelete = async () => {
  fireEvent.click(document.querySelector(".anticon-delete")!.closest("button")!);
  fireEvent.click(await screen.findByRole("button", { name: "OK" }));
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.spyOn(message, "error").mockImplementation(() => undefined as never);
});

describe("MicroscopicImageGallery — image changes wait for the addendum draft", () => {
  it("deletes only once the draft is in place", async () => {
    const ensure = vi.fn().mockResolvedValue(true);
    mockDelete.mockResolvedValue(undefined);
    renderGallery(ensure);

    await confirmDelete();

    await waitFor(() => expect(mockDelete).toHaveBeenCalledWith(3));
    expect(ensure.mock.invocationCallOrder[0]).toBeLessThan(mockDelete.mock.invocationCallOrder[0]);
  });

  it("leaves the image alone when the draft could not be saved", async () => {
    const ensure = vi.fn().mockResolvedValue(false);
    renderGallery(ensure);

    await confirmDelete();

    await waitFor(() => expect(ensure).toHaveBeenCalled());
    expect(mockDelete).not.toHaveBeenCalled();
  });

  it("says why a refused delete failed instead of only logging it", async () => {
    mockDelete.mockRejectedValue({ response: { status: 423, data: { detail: "Case is locked (status: signed out)." } } });
    renderGallery(vi.fn().mockResolvedValue(true));

    await confirmDelete();

    await waitFor(() =>
      expect(message.error).toHaveBeenCalledWith("Case is locked (status: signed out)."),
    );
  });

  it("toggles show-in-report only once the draft is in place", async () => {
    const ensure = vi.fn().mockResolvedValue(false);
    renderGallery(ensure);

    fireEvent.click(screen.getByRole("switch"));

    await waitFor(() => expect(ensure).toHaveBeenCalled());
    expect(mockUpdate).not.toHaveBeenCalled();
  });
});
