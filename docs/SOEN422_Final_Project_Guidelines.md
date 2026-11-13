# SOEN 422 – Fall 2026 Final Project Guidelines

**Concordia University**  
**Embedded Systems/Software**

## General Objective

Apply the concepts and skills acquired during the course to propose, design, build, and test a prototype of an embedded system based on Arduino, considering technical, economic, and ethical aspects in the processes of design and development.

## General Guidelines

- The general topic this term is **Urban Micromobility**[^1].
- Projects will be self-defined and individual. However, we encourage "joint" projects where each project interacts with others (maybe 1-2 others, 3 members maximum) to form a bigger system.
- Your project proposal and later design changes must be approved by the teaching team.
- The embedded system must depend on the microcontroller(s) included in the kit (Arduino/TTGO). However, integration with other development boards may be accepted upon approval of the teaching team.
- Additional components will be available to students on demand. Check Moodle for the complete list of extra components available in the lab.
- Students are responsible for providing any component needed for their final project when it is not included in the basic kit nor in the list of extra components. It is the student's responsibility to ensure that extra components purchased for the project arrive on time according to the course schedule and deadlines.

## Project Proposal

Prepare and submit a 2-page document that describes your project idea. The document must include the following sections:

### Page 1

- **Problem:** description of the problem you intend to solve with your system.
- **Proposed Solution:** description of the proposed system. You should consider the following aspects in the design of your solution:
  - The embedded system uses input/output data from/to sensors/actuators (different from LEDs), or both.
  - The embedded system uses an Arduino microcontroller, or a TTGO (if the latter suffices the technical requirements), or both.
  - The embedded device connects to the Internet using a wireless technology (e.g., WiFi or LoRa).
  - The application’s logic is distributed and involves at least the embedded device and a server on the Internet—or a cloud-based platform—for decision-making tasks.
  - The application messages travel in both directions (uplink and downlink).
  - The embedded device provides a user interface to confirm it is working fine. Examples of user interfaces are a web page, an LCD display, etc.
  - Two or more embedded devices may connect using a wireless local technology (e.g., Bluetooth or ZigBee)

### Page 2

- **Initial design of your system.** This could be expressed in the form of a functional block diagram (i.e., system components and their relations), a flow diagram, a state machine, etc.
- **Hardware:** A preliminary list of the required hardware.

**Note 1:** Check the Project’s Rubric for a detailed list of the aspects we expect to see in the final projects.

**Note 2:** The teaching team will discuss and approve the proposals on week **8**. If the team suggests changes, you will have to resubmit the proposal at most one week later, to get the approval.

## Project Check-in

- Submit a 1-page document that describes what has been done so far. The report should list all the tasks needed in the project, with an identification of tasks completed and tasks pending. It is expected that you show around 1/3 of progress in your project by the check-in date.
- Show what you have implemented so far to the teaching team during the lab session of week 10.

## Project Demonstration

Before your demo appointment you must:

- Submit the source code of your project and a link to a 5-minute video showcasing the functionality of your system.
- Ensure the prototype is ready for demonstration

During your demo appointment you will:

- Give a 5-minute presentation to explain your project. The presentation must be accompanied by 3 slides: (1) main problem and proposed solution, (2) functional block diagram or high-level schematic hardware diagram, and (3) design assessment.
- The design assessment must include your reflections regarding: reliability of the solution, cost, safety considerations, security considerations, and ethical considerations.
- Give a 5-minute **live demonstration** of your system. Make sure to showcase all the functionalities during the allocated time.

**Note:** For reasons of fairness, all groups must upload the final version of the source codes on the same date. At the time of demonstrations, students will use the source code downloaded directly from Moodle to ensure they are using the submitted version of the code.

## Plagiarism and AI tools usage

### Plagiarism Policy

Academic integrity is strictly enforced throughout this project.

- **Original Work:** Your submission must represent your own original work and critical thinking.
- **Attribution:** If your project builds upon, adapts, or incorporates existing research, code, datasets, or methodologies from other authors or open-source projects, you **must** provide proper and complete citations and references.
- **Consequences:** Plagiarism of any kind will not be tolerated and will result in severe academic penalties in accordance with institutional policy.

### AI Tool Usage & Disclosure Policy

The use of Artificial Intelligence (AI) tools (such as ChatGPT, Claude, GitHub Copilot, etc.) is permitted for any stage of this project—from conception and design to development and operation. However, transparency is mandatory.

If you utilize AI tools, you **must include a dedicated AI Usage Disclosure section** in your final project report. This section must comprehensively detail:

- **Identification:** The specific AI tool(s) and underlying model(s) used (e.g., OpenAI GPT-4o, Anthropic Claude 3.5 Sonnet).
- **Scope of Involvement:** Exactly which phases or parts of the project the AI was involved in (e.g., brainstorming, architectural design, debugging, code generation, documentation).
- **Process & Iteration:** A description of how the collaboration took place, including the nature of your prompts and the number of iterations required to reach the final result.
- **Lifecycle Integration:** A brief narrative explaining how AI tools assisted you across the entire project lifecycle, from initial conception/design through to final project operation and testing.

Briefly evaluate your experience using AI tools during the project by identifying:

- **Three Key Strengths:** Detail 3 specific ways the AI tool added value to your project (e.g., accelerating initial code generation, brainstorming novel architectural ideas, assisting with complex debugging).
- **Three Key Weaknesses:** Detail 3 specific limitations or drawbacks you encountered (e.g., generating inaccurate or outdated code/hallucinations, failing to grasp complex context, requiring extensive prompt iterations).

## Important Dates and Deadlines

- Project proposal (2 pages): **Nov 1, 2026, at 23:59**
- Project check-in (1 page): **Nov 15, 2026, at 23:59**
- Source code files and link to video: **Nov 30, 2026, at 23:59**
- Presentation file: **Dec 1, 2026, at noon (12:00 pm)**
- In-person demonstration of the final prototype: **Dec 1–3 and Dec 8–10, 2026, during lab sessions.** More details will be posted in Moodle.

[^1]: Two article that describes typical problems and applications in the urban micromobility domain is provided with the project materials.
