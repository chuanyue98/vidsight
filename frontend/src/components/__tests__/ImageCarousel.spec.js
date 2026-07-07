import { describe, it, expect } from "vitest";
import { mount } from "@vue/test-utils";
import ImageCarousel from "../ImageCarousel.vue";

describe("ImageCarousel.vue", () => {
  it("renders single image cleanly without controls", () => {
    const wrapper = mount(ImageCarousel, {
      props: {
        srcs: ["/img1.jpg"]
      }
    });
    expect(wrapper.find(".vs-carousel-container").exists()).toBe(true);
    expect(wrapper.find(".vs-carousel-img").attributes("src")).toBe("/img1.jpg");
    expect(wrapper.find(".vs-carousel-btn").exists()).toBe(false);
    expect(wrapper.find(".vs-carousel-badge").exists()).toBe(false);
    expect(wrapper.find(".vs-carousel-dots").exists()).toBe(false);
    wrapper.unmount();
  });

  it("does not render when srcs array is empty", () => {
    const wrapper = mount(ImageCarousel, {
      props: {
        srcs: []
      }
    });
    expect(wrapper.find(".vs-carousel-container").exists()).toBe(false);
    wrapper.unmount();
  });

  it("renders multiple images and handles full navigation (prev, next, dots)", async () => {
    const wrapper = mount(ImageCarousel, {
      props: {
        srcs: ["/img1.jpg", "/img2.jpg", "/img3.jpg"]
      }
    });
    expect(wrapper.find(".vs-carousel-badge").text()).toBe("1 / 3");
    expect(wrapper.find(".vs-carousel-btn.right").exists()).toBe(true);
    expect(wrapper.find(".vs-carousel-btn.left").exists()).toBe(false);

    // Click Next -> moves to index 1
    await wrapper.find(".vs-carousel-btn.right").trigger("click");
    expect(wrapper.find(".vs-carousel-badge").text()).toBe("2 / 3");
    expect(wrapper.find(".vs-carousel-btn.left").exists()).toBe(true);

    // Click Prev -> moves back to index 0
    await wrapper.find(".vs-carousel-btn.left").trigger("click");
    expect(wrapper.find(".vs-carousel-badge").text()).toBe("1 / 3");

    // Jump directly using dots (role="tab")
    const dots = wrapper.findAll(".vs-carousel-dot");
    expect(dots).toHaveLength(3);

    await dots[2].trigger("click"); // Click 3rd dot -> index 2
    expect(wrapper.find(".vs-carousel-badge").text()).toBe("3 / 3");
    expect(wrapper.find(".vs-carousel-btn.right").exists()).toBe(false); // Last page hides right button
    expect(dots[2].classes()).toContain("active");

    wrapper.unmount();
  });

  it("reacts to container arrow key presses for navigation", async () => {
    const wrapper = mount(ImageCarousel, {
      props: {
        srcs: ["/img1.jpg", "/img2.jpg"]
      }
    });

    const container = wrapper.find(".vs-carousel-container");
    expect(container.attributes("tabindex")).toBe("0");
    expect(wrapper.find(".vs-carousel-badge").text()).toBe("1 / 2");

    // Press ArrowRight
    await container.trigger("keydown.right");
    expect(wrapper.find(".vs-carousel-badge").text()).toBe("2 / 2");

    // Press ArrowLeft
    await container.trigger("keydown.left");
    expect(wrapper.find(".vs-carousel-badge").text()).toBe("1 / 2");

    wrapper.unmount();
  });

  it("resets activeIndex to 0 when srcs prop changes", async () => {
    const wrapper = mount(ImageCarousel, {
      props: {
        srcs: ["/img1.jpg", "/img2.jpg", "/img3.jpg"]
      }
    });

    // Move to last image
    await wrapper.find(".vs-carousel-btn.right").trigger("click");
    await wrapper.find(".vs-carousel-btn.right").trigger("click");
    expect(wrapper.find(".vs-carousel-badge").text()).toBe("3 / 3");

    // Update props to different list
    await wrapper.setProps({ srcs: ["/img4.jpg", "/img5.jpg"] });
    expect(wrapper.find(".vs-carousel-badge").text()).toBe("1 / 2");

    wrapper.unmount();
  });
});
